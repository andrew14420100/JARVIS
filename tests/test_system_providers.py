"""Rotazione provider free: 429/cooldown/budget/opt-in Gemini/fallback onesto.

Nessuna rete: provider finti che sollevano errori httpx costruiti a mano.
"""
import time

import httpx
import pytest

from jarvis.system.cloud import (
    TASK_CHAINS,
    CloudProvider,
    OpenAICompatFree,
    ProviderRouter,
    QuotaTracker,
    build_default_providers,
)


def http_error(status: int, retry_after: str | None = None) -> httpx.HTTPStatusError:
    headers = {"Retry-After": retry_after} if retry_after else {}
    request = httpx.Request("POST", "https://provider.example/v1/chat/completions")
    response = httpx.Response(status, headers=headers, request=request)
    return httpx.HTTPStatusError(f"HTTP {status}", request=request, response=response)


class FakeProvider(CloudProvider):
    def __init__(self, name, behavior="ok", opt_in_env=None):
        self.name = name
        self.behavior = behavior  # "ok" | Exception da sollevare
        self.opt_in_env = opt_in_env
        self.calls = 0

    def configured(self):
        return self.enabled()

    def chat(self, messages, task):
        self.calls += 1
        if isinstance(self.behavior, BaseException):
            raise self.behavior
        return {"ok": True, "content": f"risposta {self.name}", "provider": self.name,
                "model": "fake", "usage": {"total_tokens": 10}}


class FakeLocal:
    def __init__(self, ok=False):
        self.ok = ok

    def available_models(self):
        return ["locale-1"] if self.ok else []

    def chat(self, messages, text_for_route=""):
        if self.ok:
            return {"ok": True, "content": "risposta locale", "provider": "locale"}
        return {"ok": False, "error": "nessun modello locale installato"}


@pytest.fixture()
def quota(tmp_path):
    return QuotaTracker(tmp_path / "quota.sqlite3")


def make_router(quota, providers, local_ok=False):
    return ProviderRouter(FakeLocal(ok=local_ok), quota, providers=providers)


# --- rotazione su quota esaurita -------------------------------------------

def test_rotazione_su_429_e_cooldown_persistito(quota, tmp_path):
    groq = FakeProvider("groq-free", http_error(429, retry_after="120"))
    cf = FakeProvider("cloudflare-workers-ai")
    router = make_router(quota, [cf, groq])  # ordine input irrilevante: decide la catena

    out = router.chat([{"role": "user", "content": "ciao"}], "ciao", "conversation")

    assert out["ok"] and out["provider"] == "cloudflare-workers-ai"
    assert out["attempted"] == ["groq-free", "cloudflare-workers-ai"]
    assert any("429" in e and "cooldown" in e for e in out["fallback_errors"])
    # Retry-After rispettato e cooldown persistito su SQLite (nuova istanza lo vede).
    until = QuotaTracker(tmp_path / "quota.sqlite3").cooldown_until("groq-free")
    assert until is not None
    assert 100 < until - time.time() <= 120


@pytest.mark.parametrize("status", [402, 403])
def test_cooldown_anche_su_402_403(quota, status):
    groq = FakeProvider("groq-free", http_error(status))
    cf = FakeProvider("cloudflare-workers-ai")
    router = make_router(quota, [groq, cf])

    out = router.chat([], "ciao", "fast")

    assert out["ok"] and out["provider"] == "cloudflare-workers-ai"
    assert quota.cooldown_until("groq-free") is not None


def test_provider_in_cooldown_viene_saltato(quota):
    quota.set_cooldown("groq-free", 600, "HTTP 429 quota")
    groq = FakeProvider("groq-free")
    cf = FakeProvider("cloudflare-workers-ai")
    router = make_router(quota, [groq, cf])

    out = router.chat([], "ciao", "conversation")

    assert out["ok"] and out["provider"] == "cloudflare-workers-ai"
    assert groq.calls == 0
    assert any("cooldown" in e for e in out["fallback_errors"])


def test_errore_non_quota_ruota_senza_cooldown(quota):
    groq = FakeProvider("groq-free", RuntimeError("connessione caduta"))
    cf = FakeProvider("cloudflare-workers-ai")
    router = make_router(quota, [groq, cf])

    out = router.chat([], "ciao", "conversation")

    assert out["ok"] and out["provider"] == "cloudflare-workers-ai"
    assert quota.cooldown_until("groq-free") is None


# --- budget giornaliero -----------------------------------------------------

def test_budget_raggiunto_salta_provider(quota, monkeypatch):
    monkeypatch.setenv("JARVIS_BUDGET_GROQ_FREE_REQUESTS", "1")
    quota.record("groq-free", tokens=5)  # 1 richiesta già fatta oggi
    groq = FakeProvider("groq-free")
    cf = FakeProvider("cloudflare-workers-ai")
    router = make_router(quota, [groq, cf])

    out = router.chat([], "ciao", "conversation")

    assert out["ok"] and out["provider"] == "cloudflare-workers-ai"
    assert groq.calls == 0
    assert any("budget" in e for e in out["fallback_errors"])


def test_status_avvisa_all_80_percento_del_budget(quota, monkeypatch):
    monkeypatch.setenv("JARVIS_BUDGET_GROQ_FREE_TOKENS", "1000")
    quota.record("groq-free", tokens=800)
    router = make_router(quota, [FakeProvider("groq-free")])

    status = router.status()

    groq = status["providers"][0]
    assert groq["budget"]["tokens"]["warning"] is True
    assert groq["budget"]["tokens"]["exceeded"] is False
    assert any("groq-free" in w and "80%" in w for w in status["warnings"])


# --- Gemini opt-in ----------------------------------------------------------

def test_gemini_disattivato_senza_flag_anche_con_chiave(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chiave-finta-di-test")
    monkeypatch.delenv("JARVIS_ENABLE_GEMINI_FREE", raising=False)
    gemini = {p.name: p for p in build_default_providers()}["gemini-free-optin"]

    assert gemini.enabled() is False
    assert gemini.configured() is False


def test_gemini_attivo_solo_con_flag_esplicito(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chiave-finta-di-test")
    monkeypatch.setenv("JARVIS_ENABLE_GEMINI_FREE", "1")
    gemini = {p.name: p for p in build_default_providers()}["gemini-free-optin"]

    assert gemini.enabled() is True
    assert gemini.configured() is True
    assert "generativelanguage.googleapis.com" in gemini.base


def test_router_salta_gemini_disattivato(quota, monkeypatch):
    monkeypatch.delenv("JARVIS_ENABLE_GEMINI_FREE", raising=False)
    gemini = FakeProvider("gemini-free-optin", opt_in_env="JARVIS_ENABLE_GEMINI_FREE")
    router = make_router(quota, [gemini])

    out = router.chat([], "ciao", "conversation")

    assert gemini.calls == 0
    assert out["ok"] is False and out["queue_suggested"] is True


# --- tutte le quote finite --------------------------------------------------

def test_tutte_quote_finite_errore_onesto_e_coda_suggerita(quota):
    groq = FakeProvider("groq-free", http_error(429, retry_after="300"))
    cf = FakeProvider("cloudflare-workers-ai", http_error(402))
    router = make_router(quota, [groq, cf], local_ok=False)

    out = router.chat([], "ciao", "reasoning")

    assert out["ok"] is False
    assert out["queue_suggested"] is True
    assert out["retry_after_seconds"] is not None and out["retry_after_seconds"] <= 300
    assert "accodarla" in out["error"]  # messaggio umano, senza gergo quota
    assert out["local_error"]


def test_quote_finite_ma_locale_disponibile(quota):
    groq = FakeProvider("groq-free", http_error(429))
    router = make_router(quota, [groq], local_ok=True)

    out = router.chat([], "ciao", "conversation")

    assert out["ok"] and out["source"] == "llama.cpp-locale"
    assert any("429" in e for e in out["fallback_errors"])


# --- catene per compito e modelli ------------------------------------------

def test_catene_per_compito_priorita_privacy():
    for task, chain in TASK_CHAINS.items():
        assert chain[-1] == "gemini-free-optin", task  # Gemini sempre ultimo/opt-in
    assert TASK_CHAINS["conversation"][:2] == ["groq-free", "cloudflare-workers-ai"]
    assert TASK_CHAINS["vision"][0] == "cloudflare-workers-ai"  # gpt-oss non vede immagini
    assert set(TASK_CHAINS) == {"fast", "conversation", "reasoning", "coding",
                                "planning", "research", "vision"}


def test_router_segue_catena_del_compito(quota):
    providers = [FakeProvider(name, http_error(429))
                 for name in ("nvidia-nim", "sambanova-free", "cloudflare-workers-ai")]
    providers.append(FakeProvider("groq-free"))
    router = make_router(quota, providers)

    out = router.chat([], "scrivi codice", "coding")

    # coding: groq -> cloudflare -> sambanova -> nvidia; groq risponde subito.
    assert out["attempted"] == ["groq-free"]
    assert [p.name for p in router.chain_for("coding")][:4] == [
        "groq-free", "cloudflare-workers-ai", "sambanova-free", "nvidia-nim"]


def test_modelli_groq_per_compito_e_override_env(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "chiave-finta-di-test")
    monkeypatch.delenv("JARVIS_GROQ_MODEL", raising=False)
    groq = {p.name: p for p in build_default_providers()}["groq-free"]

    assert groq.model_for("reasoning") == "openai/gpt-oss-120b"
    assert groq.model_for("coding") == "openai/gpt-oss-120b"
    assert groq.model_for("fast") == "openai/gpt-oss-20b"
    assert groq.model_for("conversation") == "openai/gpt-oss-20b"

    monkeypatch.setenv("JARVIS_GROQ_MODEL", "modello-forzato")
    assert groq.model_for("reasoning") == "modello-forzato"


def test_provider_default_completi_e_openrouter_free_specifico(monkeypatch):
    for var in ("GROQ_API_KEY", "NVIDIA_API_KEY", "SAMBANOVA_API_KEY", "OVH_API_KEY",
                "COHERE_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY",
                "JARVIS_ENABLE_KILO_TRIAL", "JARVIS_ENABLE_COHERE_TRIAL", "JARVIS_ENABLE_GEMINI_FREE"):
        monkeypatch.delenv(var, raising=False)
    providers = {p.name: p for p in build_default_providers()}

    assert set(providers) == {
        "groq-free", "cloudflare-workers-ai", "ovhcloud-ai-endpoints", "sambanova-free",
        "nvidia-nim", "openrouter-free", "huggingface-inference", "kilo-anon-trial", "cohere-trial",
        "gemini-free-optin"}
    assert providers["nvidia-nim"].base == "https://integrate.api.nvidia.com/v1"
    openrouter = providers["openrouter-free"]
    assert isinstance(openrouter, OpenAICompatFree)
    assert openrouter.model_for("conversation").endswith(":free")
    assert openrouter.model_for("conversation") != "openrouter/free"
    assert "trial" in providers["cohere-trial"].free_note.lower()
    # Provider anonimo di prova: presente ma disattivato senza opt-in esplicito.
    assert providers["kilo-anon-trial"].enabled() is False
    assert "PROVA" in providers["kilo-anon-trial"].free_note
    # Senza chiavi nessun provider cloud risulta configurato: niente finzioni.
    assert not any(p.configured() for p in providers.values())
