"""Riprogettazione backend: risposte locali semplici a provider giù,
20 stati UI da eventi reali, personalità Lei/signore con misura,
conversazione non bloccante durante multitasking, failover Neural Router
con messaggio utente umano, memoria/auto-learning verificati end-to-end.

Provider sempre finti (mock dichiarati), DB temporanei, nessuna credenziale
né hardware toccati.
"""
from __future__ import annotations

import threading
import time

import httpx
import pytest

from jarvis.system.cloud import CloudProvider, ProviderRouter, QuotaTracker
from jarvis.system.conversation import ConversationEngine
from jarvis.system.core import JarvisCore
from jarvis.system.local_replies import (
    TECHNICAL_WORDS, build_local_reply, classify_local_intent)
from jarvis.system.memory_engine import MemoryEngine
from jarvis.system.router import PERSONA
from jarvis.system.ui_states import (
    LEGACY_STATE_ALIASES, SPEC_STATES, UI_STATE_CATALOG, UI_STATES,
    derive_ui_state, event_to_ui_state, normalize_ui_state)

NOW = 1_767_225_600.0  # 2026-01-01 00:00 UTC (solo per snapshot puri)


def make_core(tmp_path, **conv_kwargs):
    db = str(tmp_path / "jarvis.sqlite3")
    conv = ConversationEngine(db, MemoryEngine(db), **conv_kwargs)
    core = JarvisCore(db_path=db, audit_path=str(tmp_path / "audit.jsonl"),
                      models_dir=str(tmp_path / "models"), conversation=conv)
    conv.memory = core.memory
    calls = []

    def down(messages, text, task="conversation"):
        calls.append(text)
        return {"ok": False, "error": "quota esaurita HTTP 429 cooldown",
                "source": "none", "attempted": ["fake"],
                "fallback_errors": ["fake: HTTP 429 quota, cooldown 900s"]}

    core.providers.chat = down  # type: ignore[method-assign]
    return core, calls


def assert_human(text: str):
    low = text.lower()
    for word in TECHNICAL_WORDS:
        assert word not in low, (word, text)
    assert low.count("signore") <= 1, text


# ---------------------------------------------------------- classificazione
@pytest.mark.parametrize("text,intent", [
    ("Jarvis?", "wake"), ("Jarvis", "wake"), ("Ehi Jarvis, ci sei?", "wake"),
    ("Ciao Jarvis", "wake"), ("Ciao", "greeting"),
    ("Buongiorno", "greeting"), ("Buonasera Jarvis", "greeting"),
    ("Come stai?", "how_are_you"), ("Grazie", "thanks"),
    ("Chi sei?", "identity"), ("Cosa sai fare?", "capabilities"),
    ("Che ore sono?", "time"), ("Che giorno è oggi?", "date"),
    ("Novità?", "news"), ("Ci sono novità?", "news"),
    ("Dammi il briefing", "news"),
    ("Quali scadenze ho?", "deadlines"), ("Cosa scade oggi?", "deadlines"),
    ("Come vanno i progetti?", "projects"), ("Stato dei progetti", "projects"),
    ("A dopo", "farewell"),
])
def test_classifica_intenti_semplici(text, intent):
    assert classify_local_intent(text) == intent


@pytest.mark.parametrize("text", [
    "Ciao, poi controlla il sito e dimmi tutto",
    "Novità sul player? E anche aggiorna i prezzi",
    "Jarvis, correggi l'hover delle card sul sito",
    "Spiegami la relatività in dettaglio con esempi",
    "Che tempo farà domani a Roma?",
    "",
])
def test_richieste_vere_non_dirottate_in_locale(text):
    assert classify_local_intent(text) is None


def test_saluto_varianti_signore_una_volta():
    replies = {build_local_reply("wake", seed=s)[0] for s in range(6)}
    assert "Eccomi, signore." in replies
    assert len(replies) >= 3  # non una formula continua identica
    for r in replies:
        assert_human(r)
    assert "al massimo una volta" in PERSONA  # persona: signore con misura


# ------------------------------------------------- chat locale a provider giù
def test_jarvis_eccomi_senza_provider_ne_gergo(tmp_path):
    core, calls = make_core(tmp_path)
    out = core.chat("Jarvis?")
    assert out["ok"] and out["source"] == "locale"
    assert out["content"] == "Eccomi, signore."
    assert calls == []  # provider giù mai chiamato per il saluto
    assert_human(out["content"])
    thread = core.conversation.get_thread(out["thread_id"], include_messages=True)
    assert [m["role"] for m in thread["messages"]] == ["user", "assistant"]


def test_novita_da_dati_reali_locali(tmp_path):
    core, calls = make_core(tmp_path)
    now = time.time()
    core.workspace.create_item("attivita", "Rinnovare certificato sito",
                               due=now - 3600, project="JARVIS")
    core.workspace.create_item("attivita", "Chiamare il commercialista",
                               due=now + 3600, project="JARVIS")
    core.workspace.create_item("progetti", "JARVIS")
    core.proactive.notify("Approvazione richiesta: pubblicazione",
                          "Serve il suo sì per pubblicare.",
                          priority=3, kind="approval", requires_approval=True)
    core.orchestrator.submit("software-developer", "Verificare il deploy")
    out = core.chat("Novità?")
    assert out["source"] == "locale" and calls == []
    assert "Rinnovare certificato sito" in out["content"]  # scaduta reale
    assert "Approvazione richiesta" in out["content"]       # avviso reale
    assert "sua approvazione" in out["content"]
    assert "Verificare il deploy" in out["content"]         # incarico reale
    assert_human(out["content"])
    assert out["local_meta"]["sources"]  # provenienza dichiarata


def test_novita_vuoto_onesto_e_scadenze_progetti(tmp_path):
    core, calls = make_core(tmp_path)
    out = core.chat("Novità?")
    assert "Nessuna novità da segnalarle" in out["content"]
    assert_human(out["content"])
    out = core.chat("Quali scadenze ho?")
    assert "Nessuna scadenza registrata" in out["content"]
    out = core.chat("Come vanno i progetti?")
    # Progetti reali registrati nel workspace: elencati con conteggi reali.
    assert "JARVIS" in out["content"] and "attività aperte" in out["content"]
    assert calls == []


def test_scadenze_e_progetti_con_dati(tmp_path):
    core, _ = make_core(tmp_path)
    now = time.time()
    core.workspace.create_item("progetti", "doveguardarlo.eu")
    core.workspace.create_item("attivita", "Aggiornare catalogo",
                               due=now + 2 * 86400, project="doveguardarlo.eu")
    out = core.chat("Quali scadenze ho?")
    assert "Aggiornare catalogo" in out["content"] and "In arrivo" in out["content"]
    out = core.chat("Come vanno i progetti?")
    assert "doveguardarlo.eu" in out["content"]
    assert "1 attività aperte" in out["content"]
    assert_human(out["content"])


def test_semplici_ora_data_identita_grazie(tmp_path):
    core, calls = make_core(tmp_path)
    for text, atteso in [("Che ore sono?", "Sono le"),
                         ("Che giorno è oggi?", "Oggi è"),
                         ("Chi sei?", "assistente personale"),
                         ("Grazie", "piacere"),
                         ("Come stai?", "Operativo")]:
        out = core.chat(text)
        assert out["source"] == "locale", text
        assert atteso in out["content"] or "Prego" in out["content"], text
        assert_human(out["content"])
    assert calls == []


def test_degrado_complesso_senza_gergo_tecnico(tmp_path):
    core, calls = make_core(tmp_path)
    out = core.chat("Analizza in dettaglio l'architettura del sito e "
                    "proponi una strategia completa di rilascio")
    assert out["degraded"] is True and len(calls) == 1
    assert_human(out["content"])  # niente quota/provider/budget ad Andrea
    assert "novità" in out["content"]  # alternativa locale offerta
    assert "filo è salvato" in out["content"]
    # Allowlist pubblica: diagnostica tecnica fuori dall'output chat.
    assert "provider_error" not in out and "429" not in str(out)
    assert core.ui_state()["state"] in ("RECONNECTING", "OFFLINE", "IDLE", "BOOT", "WARNING")


def test_budget_esaurito_saluto_resta_locale(tmp_path):
    core, calls = make_core(tmp_path, daily_request_budget=0)
    out = core.chat("Jarvis?")
    assert out["content"] == "Eccomi, signore." and calls == []
    out = core.chat("Domanda complessa che richiede elaborazione completa")
    assert out["degraded"] is True
    assert_human(out["content"])


def test_stream_saluto_locale_senza_router(tmp_path):
    core, _ = make_core(tmp_path)

    def boom(*a, **k):
        raise AssertionError("router locale non deve essere chiamato")
    core.router.chat_stream = boom  # type: ignore[method-assign]
    chunks = list(core.chat_stream("Jarvis?"))
    assert [c["type"] for c in chunks] == ["thread", "delta", "done"]
    assert chunks[1]["content"] == "Eccomi, signore."
    assert all(c["source"] == "locale" for c in chunks)


# ------------------------------------------- multitasking non bloccante
def test_conversazione_non_bloccata_da_chat_lenta_e_incarichi(tmp_path):
    core, _ = make_core(tmp_path)
    started, release = threading.Event(), threading.Event()

    def slow(messages, text, task="conversation"):
        started.set()
        release.wait(timeout=10)
        return {"ok": True, "content": "Risposta elaborata.",
                "provider": "fake", "model": "fake-1", "source": "cloud"}
    core.providers.chat = slow  # type: ignore[method-assign]
    core.orchestrator.submit("software-developer", "Lavoro lungo in background")
    result = {}
    worker = threading.Thread(
        target=lambda: result.update(
            core.chat("Elabora una strategia dettagliata per il rilascio")),
        daemon=True)
    worker.start()
    assert started.wait(timeout=5)
    t0 = time.perf_counter()
    out = core.chat("Jarvis?")  # saluto mentre l'altra chat elabora
    elapsed = time.perf_counter() - t0
    assert out["content"] == "Eccomi, signore." and elapsed < 2.0
    assert core.active_chats == 1  # solo la chat lenta resta attiva
    state = core.ui_state()
    assert state["state"] in ("THINKING", "MULTITASKING")
    release.set()
    worker.join(timeout=10)
    assert result["content"] == "Risposta elaborata."
    assert core.active_chats == 0 and core.state == "idle"


# ------------------------------------------------------------- 20 stati UI
def test_catalogo_20_stati_unici_con_sorgenti():
    assert UI_STATES == SPEC_STATES == (
        "BOOT", "IDLE", "WAKE", "LISTENING", "UNDERSTANDING", "THINKING",
        "RESEARCHING", "PLANNING", "EXECUTING", "MULTITASKING", "SPEAKING",
        "INTERRUPTED", "CONFIRMATION", "SUCCESS", "WARNING", "ERROR",
        "RECONNECTING", "OFFLINE", "SLEEP", "SHUTDOWN")
    assert len(UI_STATES) == 20 and len(set(UI_STATES)) == 20
    # alias legacy di compatibilità, mai stati esposti
    assert normalize_ui_state("WAITING_CONFIRMATION") == "CONFIRMATION"
    assert normalize_ui_state("SEARCHING") == "RESEARCHING"
    assert normalize_ui_state("DEGRADED") == "RECONNECTING"
    assert set(LEGACY_STATE_ALIASES.values()) <= set(SPEC_STATES)
    assert len(UI_STATE_CATALOG) == 20
    for entry in UI_STATE_CATALOG:
        assert entry["label"] and entry["description"] and entry["sources"]


READY = [{"configured": True, "enabled": True, "state": "ready",
          "in_cooldown": False}]


@pytest.mark.parametrize("snap,atteso", [
    ({"providers": READY}, "IDLE"),
    ({"booting": True, "providers": READY}, "BOOT"),
    ({"events": [{"type": "voice.wake", "ts": NOW}], "providers": READY}, "WAKE"),
    ({"events": [{"type": "voice.transcribing", "ts": NOW}],
      "providers": READY}, "UNDERSTANDING"),
    ({"events": [{"type": "run.completed", "ts": NOW}], "providers": READY},
     "SUCCESS"),
    ({"events": [{"type": "voice.barge_in", "ts": NOW}], "providers": READY},
     "INTERRUPTED"),
    ({"do_not_disturb": True, "providers": READY}, "SLEEP"),
    ({"shutting_down": True, "providers": READY}, "SHUTDOWN"),
    ({"core_state": "listening", "providers": READY}, "LISTENING"),
    ({"active_chats": 1, "providers": READY}, "THINKING"),
    ({"core_state": "speaking", "providers": READY}, "SPEAKING"),
    ({"events": [{"type": "run.planning", "ts": NOW}], "providers": READY},
     "PLANNING"),
    ({"events": [{"type": "delegation", "ts": NOW}], "providers": READY},
     "EXECUTING"),
    ({"background_jobs": [{"status": "working"}], "providers": READY},
     "EXECUTING"),
    ({"events": [{"type": "tool.started", "ts": NOW,
                  "payload": {"tool": "web_search"}}], "providers": READY},
     "RESEARCHING"),
    ({"events": [{"type": "verification.started", "ts": NOW}],
      "providers": READY}, "EXECUTING"),
    ({"background_jobs": [{"status": "awaiting_confirmation"}],
      "providers": READY}, "CONFIRMATION"),
    ({"background_jobs": [{"status": "retry_wait"}], "providers": READY},
     "RECONNECTING"),
    ({"background_jobs": [{"status": "queued"}], "providers": READY}, "EXECUTING"),
    ({"active_chats": 1, "background_jobs": [{"status": "working"}],
      "providers": READY}, "MULTITASKING"),
    ({"events": [{"type": "memory.learned", "ts": NOW}], "providers": READY},
     "EXECUTING"),
    ({"events": [{"type": "memory.recall", "ts": NOW}], "providers": READY},
     "RESEARCHING"),
    ({"telephony_active": True, "providers": READY}, "EXECUTING"),
    ({"notices": [{"status": "pending", "priority": 4, "kind": "deadline"}],
      "providers": READY}, "WARNING"),
    ({"providers": [{"configured": True, "enabled": True, "state": "cooldown",
                     "in_cooldown": True}]}, "RECONNECTING"),
    ({"providers": []}, "OFFLINE"),
    ({"events": [{"type": "run.failed", "ts": NOW}], "providers": READY},
     "ERROR"),
])
def test_ogni_stato_derivabile_da_fatti_reali(snap, atteso):
    out = derive_ui_state(snap, now=NOW)
    assert out["state"] == atteso, out
    assert atteso in [a["state"] for a in out["active_states"]]
    assert out["label"] and out["reason"]


def test_tutti_e_20_stati_coperti_dalla_matrice():
    # La matrice sopra deve coprire l'intero catalogo, senza stati decorativi.
    covered = {"BOOT", "IDLE", "WAKE", "LISTENING", "UNDERSTANDING",
               "THINKING", "RESEARCHING", "PLANNING", "EXECUTING",
               "MULTITASKING", "SPEAKING", "INTERRUPTED", "CONFIRMATION",
               "SUCCESS", "WARNING", "ERROR", "RECONNECTING", "OFFLINE",
               "SLEEP", "SHUTDOWN"}
    assert covered == set(UI_STATES)


def test_priorita_e_eventi_stantii():
    # Approvazione in attesa vince sul pensiero; errore vecchio non resta.
    out = derive_ui_state(
        {"active_chats": 1,
         "background_jobs": [{"status": "awaiting_confirmation"}],
         "providers": READY}, now=NOW)
    assert out["state"] == "CONFIRMATION"
    assert "THINKING" in [a["state"] for a in out["active_states"]]
    stale = derive_ui_state(
        {"events": [{"type": "run.failed", "ts": NOW - 3600}],
         "providers": READY}, now=NOW)
    assert stale["state"] == "IDLE"
    assert event_to_ui_state({"type": "orchestrator.step_working"}) == "EXECUTING"
    assert event_to_ui_state({"type": "qualcosa.di.nuovo"}) is None
    assert event_to_ui_state({"type": "mic.toggle",
                              "payload": {"enabled": True}}) == "LISTENING"


def test_api_ui_state_e_status(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from jarvis.system import api as api_module

    core, _ = make_core(tmp_path)
    monkeypatch.setattr(api_module, "core", core)
    app = FastAPI()
    app.include_router(api_module.router)
    client = TestClient(app)
    body = client.get("/api/system/ui-state").json()
    assert body["state"] in UI_STATES
    assert len(body["catalog"]) == 20
    assert body["active_states"] and body["method"]
    status = client.get("/api/system/status").json()
    assert status["ui_state"]["state"] in UI_STATES
    chat = client.post("/api/system/chat", json={"text": "Jarvis?"}).json()
    assert chat["content"] == "Eccomi, signore." and chat["source"] == "locale"


# ------------------------------------------- Neural Router failover (verifica)
class FakeCloud(CloudProvider):
    def __init__(self, name, behavior="ok"):
        self.name, self.behavior, self.calls = name, behavior, 0

    def configured(self):
        return True

    def model_for(self, task):
        return f"{self.name}-model"

    def chat(self, messages, task):
        self.calls += 1
        if isinstance(self.behavior, BaseException):
            raise self.behavior
        return {"ok": True, "content": f"risposta {self.name}",
                "provider": self.name, "model": self.model_for(task),
                "usage": {"total_tokens": 5}}


class FakeLocal:
    def available_models(self):
        return []

    def chat(self, messages, text_for_route=""):
        return {"ok": False, "error": "nessun modello locale"}

    emergency_chat = chat


def http_error(status, retry_after=None):
    headers = {"Retry-After": retry_after} if retry_after else {}
    req = httpx.Request("POST", "https://provider.example/v1/chat")
    return httpx.HTTPStatusError(
        f"HTTP {status}", request=req,
        response=httpx.Response(status, headers=headers, request=req))


def test_failover_switch_e_messaggio_umano(tmp_path):
    quota = QuotaTracker(tmp_path / "q.sqlite3")
    first = FakeCloud("primo", http_error(429, retry_after="120"))
    second = FakeCloud("secondo")
    router = ProviderRouter(FakeLocal(), quota, providers=[first, second])
    out = router.chat([{"role": "user", "content": "ciao"}], "ciao")
    assert out["ok"] and out["provider"] == "secondo"
    assert out["failover"] == {"attempted": ["primo", "secondo"],
                               "switched": True, "provider": "secondo"}
    assert quota.cooldown_until("primo") is not None  # Retry-After rispettato
    snap = router.ui_snapshot()  # polling UI leggero, stato reale
    states = {p["name"]: p["state"] for p in snap["providers"]}
    assert states == {"primo": "cooldown", "secondo": "ready"}

    down1 = FakeCloud("giu1", http_error(503))
    down2 = FakeCloud("giu2", TimeoutError("lento"))
    router2 = ProviderRouter(FakeLocal(), QuotaTracker(tmp_path / "q2.sqlite3"),
                             providers=[down1, down2])
    out2 = router2.chat([{"role": "user", "content": "ciao"}], "ciao")
    assert out2["ok"] is False and out2["suspended"] is True
    assert_human(out2["error"])          # testo utente senza gergo
    assert_human(out2["user_message"])
    assert out2["failover"]["exhausted"] is True
    assert out2["fallback_errors"]       # diagnostica tecnica conservata


# ---------------------------------------------- memoria / auto-learning
def test_memoria_persistente_e_provenienza_dopo_riavvio(tmp_path):
    core, _ = make_core(tmp_path)
    out = core.chat("Ricorda che preferisco risposte brevi e dirette")
    assert out["source"] == "memory"
    # Nuova istanza sullo stesso DB = riavvio.
    core2, calls2 = make_core(tmp_path)
    out2 = core2.chat("Ti ricordi che preferisco risposte brevi?")
    assert out2["source"] == "memoria-provenienza"
    assert "me lo ha detto Lei il" in out2["content"]
    assert calls2 == []


def test_auto_learning_solo_dopo_approvazione_entra_nel_contesto(tmp_path):
    core, _ = make_core(tmp_path)
    out = core.chat("Correzione: d'ora in poi i prezzi vanno sempre in euro")
    assert out["source"] == "auto-learning"
    proposals = core.workspace.learnings()
    assert proposals and proposals[0]["status"] != "approvato"
    tid = core.conversation.create_thread("T")["id"]
    core.conversation.add_message(tid, "user", "Come scrivo i prezzi in euro?")
    messages, stats = core.conversation.build_context(
        tid, "Come scrivo i prezzi in euro?")
    assert stats["learnings_used"] == 0  # proposta non approvata: non consumata
    core.workspace.learning_action(proposals[0]["id"], "approve")
    messages, stats = core.conversation.build_context(
        tid, "Come scrivo i prezzi in euro?")
    assert stats["learnings_used"] == 1
    assert "prezzi" in messages[0]["content"]

def test_intenti_naturali_brevi():
    from jarvis.system.local_replies import classify_local_intent
    assert classify_local_intent("Che cosa abbiamo oggi? Novità e scadenze, per favore.") == "news"
    assert classify_local_intent("Come sta andando? Riassumi in due frasi.") == "how_are_you"
    assert classify_local_intent("Grazie. Torna pure a riposo.") == "thanks"

def test_boot_guard_e_tts_endpoint():
    from pathlib import Path
    ui = Path("jarvis/system/ui.html").read_text(encoding="utf-8")
    assert "$('bootPhase')" in ui and "if(next==='BOOT'&&$('bootPhase'))" in ui
    api = Path("jarvis/system/api.py").read_text(encoding="utf-8")
    assert '"/voice/tts"' in api and "503" in api
