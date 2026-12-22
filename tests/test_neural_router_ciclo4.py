"""Ciclo 4 Neural Router: failover quota/timeout/lentezza/irraggiungibile,
checkpoint/idempotenza/sospensione-ripresa, privacy, metriche, priorità.

Mock locali; verifica reale Kilo opt-in solo se JARVIS_TEST_KILO_LIVE=1
(dichiarata, senza chiavi, prompt non sensibile).
"""
import os
import time

import httpx
import pytest

from jarvis.system.autonomy import checkpoint_from_steps, idempotency_key_for
from jarvis.system.cloud import (
    CloudProvider, ProviderRouter, QuotaTracker, classify_provider_error,
)
from jarvis.system.queue import TaskQueue


def http_error(status, retry_after=None):
    headers = {"Retry-After": retry_after} if retry_after else {}
    request = httpx.Request("POST", "https://provider.example/v1/chat/completions")
    response = httpx.Response(status, headers=headers, request=request)
    return httpx.HTTPStatusError(f"HTTP {status}", request=request, response=response)


class FakeProvider(CloudProvider):
    def __init__(self, name, behavior="ok", delay=0.0, opt_in_env=None):
        self.name = name
        self.behavior = behavior
        self.delay = delay
        self.opt_in_env = opt_in_env
        self.calls = 0

    def configured(self):
        return self.enabled()

    def model_for(self, task):
        return f"{self.name}-model"

    def chat(self, messages, task):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if isinstance(self.behavior, BaseException):
            raise self.behavior
        if callable(self.behavior):
            return self.behavior(self.calls)
        return {"ok": True, "content": f"risposta {self.name}",
                "provider": self.name, "model": self.model_for(task),
                "usage": {"total_tokens": 12}}


class FakeLocal:
    def __init__(self, ok=False):
        self.ok = ok
        self.emergency_calls = 0

    def available_models(self):
        return ["locale-1"] if self.ok else []

    def chat(self, messages, text_for_route=""):
        return {"ok": self.ok, "content": "locale", "provider": "locale"} \
            if self.ok else {"ok": False, "error": "nessun modello locale"}

    def emergency_chat(self, messages, text_for_route=""):
        self.emergency_calls += 1
        return {"ok": True, "content": "emergenza locale",
                "provider": "llama.cpp-locale", "model": "locale-1"} \
            if self.ok else {"ok": False, "error": "nessun modello locale"}


@pytest.fixture()
def quota(tmp_path):
    return QuotaTracker(tmp_path / "q.sqlite3")


def router(quota, providers, local_ok=False, **kw):
    return ProviderRouter(FakeLocal(ok=local_ok), quota,
                          providers=providers, **kw)


MSG = [{"role": "user", "content": "ciao"}]


def test_classify_errori():
    assert classify_provider_error(http_error(429)) == "quota"
    assert classify_provider_error(TimeoutError("x")) == "timeout"
    assert classify_provider_error(httpx.ConnectError(
        "refused", request=httpx.Request("POST", "https://x.example"))) == "unreachable"
    assert classify_provider_error(http_error(503)) == "http_5xx"
    assert classify_provider_error(http_error(401)) == "auth"
    assert classify_provider_error(http_error(400)) == "client"


def test_failover_timeout_e_irraggiungibile_con_cooldown(quota):
    slow = FakeProvider("groq-free", delay=0.6)
    down = FakeProvider("cloudflare-workers-ai",
                        httpx.ConnectError("refused", request=httpx.Request(
                            "POST", "https://x.example")))
    ok = FakeProvider("sambanova-free")
    r = router(quota, [slow, down, ok], attempt_timeout_seconds=0.15)
    out = r.chat(MSG, "ciao", "conversation")
    assert out["ok"] and out["provider"] == "sambanova-free"
    kinds = [a["error_kind"] for a in out["attempts"]]
    assert kinds == ["timeout", "unreachable"]
    assert quota.cooldown_until("groq-free") is not None
    assert quota.cooldown_until("cloudflare-workers-ai") is not None
    metrics = {m["provider"]: m for m in r.provider_metrics()}
    assert metrics["groq-free"]["timeouts"] == 1
    assert metrics["cloudflare-workers-ai"]["unreachable"] == 1
    assert metrics["sambanova-free"]["successes"] == 1
    assert metrics["sambanova-free"]["tokens"] == 12
    assert metrics["sambanova-free"]["cost_eur"] == 0
    assert metrics["sambanova-free"]["avg_latency_ms"] is not None


def test_lentezza_successo_declassa_provider(quota):
    slow_ok = FakeProvider("groq-free", delay=0.25)
    other = FakeProvider("cloudflare-workers-ai")
    r = router(quota, [slow_ok, other], attempt_timeout_seconds=5,
               slow_threshold_ms=100)
    out = r.chat(MSG, "ciao", "conversation")
    assert out["ok"] and out["provider"] == "groq-free"  # risposta usata
    assert quota.cooldown_until("groq-free") is not None  # ma declassato
    out2 = r.chat(MSG, "ciao", "conversation")
    assert out2["provider"] == "cloudflare-workers-ai"
    m = [x for x in r.provider_metrics() if x["provider"] == "groq-free"][0]
    assert m["slow"] == 1 and m["successes"] == 1


def test_privacy_sensibile_esclude_trial_e_standard(quota, monkeypatch):
    monkeypatch.setenv("JARVIS_ENABLE_KILO_TRIAL", "1")
    kilo = FakeProvider("kilo-anon-trial", opt_in_env="JARVIS_ENABLE_KILO_TRIAL")
    samba = FakeProvider("sambanova-free")
    groq = FakeProvider("groq-free", http_error(429, retry_after="60"))
    r = router(quota, [kilo, samba, groq])
    out = r.chat(MSG, "dati sensibili", "conversation", sensitive=True)
    assert not out["ok"] and out["suspended"]
    assert kilo.calls == 0 and samba.calls == 0 and groq.calls == 1
    assert any("sensibili" in e for e in out["fallback_errors"])
    # allowlist esplicita restringe ancora
    r2 = router(quota, [FakeProvider("groq-free"), FakeProvider("cloudflare-workers-ai")])
    out2 = r2.chat(MSG, "ciao", "conversation",
                   allowed_providers=["cloudflare-workers-ai"])
    assert out2["provider"] == "cloudflare-workers-ai"


def test_priorita_configurabili_persistenti(quota, tmp_path):
    groq, cf = FakeProvider("groq-free"), FakeProvider("cloudflare-workers-ai")
    r = router(quota, [groq, cf])
    r.set_priority("cloudflare-workers-ai", 1)
    assert [p.name for p in r.chain_for("conversation")][0] == "cloudflare-workers-ai"
    # persistono su nuova istanza stesso DB
    r2 = router(QuotaTracker(tmp_path / "q.sqlite3"), [groq, cf])
    assert r2.priorities("conversation")[0]["provider"] == "cloudflare-workers-ai"
    assert r2.priorities("conversation")[0]["configured"] is True
    out = r2.chat(MSG, "ciao", "conversation")
    assert out["provider"] == "cloudflare-workers-ai"
    history = r2.route_history()
    assert any(e["event"] == "priority_changed" for e in history)


def test_checkpoint_idempotenza_niente_duplicazioni(quota):
    groq = FakeProvider("groq-free")
    r = router(quota, [groq])
    out1 = r.chat(MSG, "ciao", "conversation", idempotency_key="req-1",
                  plan={"nodes": ["n1"]}, context={"goal": "ciao"})
    out2 = r.chat(MSG, "ciao", "conversation", idempotency_key="req-1")
    assert out1["ok"] and out2["ok"] and out2["deduplicated"] is True
    assert groq.calls == 1
    cp = r.checkpoint_status("req-1")
    assert cp["status"] == "completed" and cp["plan"] == {"nodes": ["n1"]}
    assert cp["context"]["goal"] == "ciao"


def test_sospensione_e_ripresa_automatica_quota_tornata(quota):
    state = {"fail": True}

    def behavior(calls):
        if state["fail"]:
            raise http_error(429, retry_after="0")
        return {"ok": True, "content": "ripreso", "provider": "groq-free",
                "model": "m", "usage": {}}

    groq = FakeProvider("groq-free", behavior)
    r = router(quota, [groq])
    out = r.chat(MSG, "ciao", "conversation", idempotency_key="req-2")
    assert not out["ok"] and out["suspended"] and out["queue_suggested"]
    assert out["checkpoint_status"] == "suspended"
    assert r.list_suspended()[0]["idempotency_key"] == "req-2"
    # ripresa prima del reset: resta sospesa, nessuna chiamata extra inutile
    state["fail"] = False
    resumed = r.resume_due_checkpoints(now=time.time() + 10)
    assert resumed["count"] == 1 and resumed["resumed"][0]["ok"] is True
    assert r.checkpoint_status("req-2")["status"] == "completed"
    assert r.resume_due_checkpoints(now=time.time() + 20)["count"] == 0


def test_emergenza_locale_dichiarata(quota):
    groq = FakeProvider("groq-free", http_error(429))
    r = router(quota, [groq], local_ok=True)
    out = r.chat(MSG, "ciao", "reasoning")
    assert out["ok"] and out["source"] == "llama.cpp-locale"
    assert out["emergency_local"] is True
    assert r.local.emergency_calls == 1


def test_status_metriche_quote_cronologia(quota):
    r = router(quota, [FakeProvider("groq-free"),
                       FakeProvider("openrouter-free")])
    r.chat(MSG, "ciao", "conversation")
    st = r.status()
    groq = [p for p in st["providers"] if p["name"] == "groq-free"][0]
    assert groq["state"] == "ready" and groq["privacy_tier"] == "no_retention"
    assert groq["metrics"]["successes"] == 1
    assert st["metrics"] and st["history"]
    assert st["priorities"]["conversation"]
    health = {h.name: h for h in r.provider_health()}
    assert health["openrouter-free"].quota["requests"]["remaining"] == 45


def test_checkpoint_from_steps_separa_awaiting():
    cp = checkpoint_from_steps({"nodes": []}, [
        {"node_id": "n1", "status": "completed", "result": {"ok": True}},
        {"node_id": "n2", "status": "awaiting_confirmation", "result": None},
        {"node_id": "n3", "status": "suspended", "result": None}])
    assert cp["completed_ids"] == ["n1"]
    assert cp["awaiting_confirmation_ids"] == ["n2"]
    assert cp["is_complete"] is False and cp["needs_confirmation"] is True
    assert idempotency_key_for("r", "n1", {"a": 1}) == \
        idempotency_key_for("r", "n1", {"a": 1})


def test_queue_awaiting_e_suspended_separati(tmp_path):
    q = TaskQueue(tmp_path / "t.sqlite3")
    a = q.enqueue("agent", {"goal": "x"}, dedupe_key="k-await")
    claimed = q.claim_due()
    assert q.finish(claimed["id"], {"ok": False, "needs_confirmation": True},
                    ok=False, retry=True) == "awaiting_confirmation"
    # non reclamabile, non duplicabile, non completato
    assert q.claim_due() is None
    dup = q.enqueue("agent", {"goal": "x"}, dedupe_key="k-await")
    assert dup["deduped"] and dup["awaiting_confirmation"] is True
    assert q.get(a["id"])["completed"] is False
    assert q.retry_failed() == 0  # awaiting intoccato
    assert q.confirm(a["id"])["ok"] is True
    assert q.claim_due()["id"] == a["id"]
    assert q.finish(a["id"], {"ok": False, "suspended": True,
                              "retry_after_seconds": 0},
                    ok=False, retry=True) == "suspended"
    assert q.resume_suspended()["count"] == 1
    assert q.claim_due()["id"] == a["id"]
    q.update_checkpoint(a["id"], {"plan": ["n1"], "done": ["n0"]})
    assert q.get(a["id"])["checkpoint"]["done"] == ["n0"]
    assert q.finish(a["id"], {"ok": True}) == "done"
    assert q.finish(a["id"], {"ok": False}, ok=False) == "done"  # mai riaperto
    counts = q.counts()
    assert counts["completed"] == 1 and counts["awaiting_confirmation"] == 0


@pytest.mark.skipif(os.environ.get("JARVIS_TEST_KILO_LIVE") != "1",
                    reason="verifica reale Kilo opt-in: JARVIS_TEST_KILO_LIVE=1")
def test_kilo_reale_opt_in_senza_chiavi(quota, monkeypatch):
    """Provider gratuito reale già usato (Kilo anon trial), prompt banale."""
    monkeypatch.setenv("JARVIS_ENABLE_KILO_TRIAL", "1")
    from jarvis.system.cloud import AnonymousTrialProvider
    r = router(quota, [AnonymousTrialProvider()], attempt_timeout_seconds=60)
    out = r.chat([{"role": "user", "content": "Rispondi solo: ok"}],
                 "ok", "fast")
    assert out["ok"] and out["provider"] == "kilo-anon-trial"
