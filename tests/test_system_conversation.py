"""Conversazione persistente JARVIS: thread, contesto economico, riassunti,
cache, budget con degrado elegante, attività collegate, API.

Provider sempre finto iniettato/monkeypatch, DB sempre temporaneo.
"""
from __future__ import annotations

import pytest

from jarvis.system.conversation import ConversationEngine, estimate_tokens
from jarvis.system.core import JarvisCore
from jarvis.system.memory_engine import MemoryEngine
from jarvis.system.router import PERSONA


class FakeProvider:
    """Provider finto: registra le chiamate, risponde in modo deterministico."""

    def __init__(self, reply: str = "Risposta finta, signore."):
        self.reply = reply
        self.calls: list[dict] = []

    def chat(self, messages, text, task="conversation"):
        self.calls.append({"messages": messages, "text": text, "task": task})
        return {"ok": True, "content": self.reply, "provider": "fake",
                "model": "fake-1", "source": "cloud"}


def make_core(tmp_path, fake: FakeProvider | None = None, **conv_kwargs):
    db = str(tmp_path / "jarvis.sqlite3")
    memory = MemoryEngine(db)
    conv = ConversationEngine(db, memory, **conv_kwargs)
    core = JarvisCore(db_path=db, audit_path=str(tmp_path / "audit.jsonl"),
                      models_dir=str(tmp_path / "models"), conversation=conv)
    conv.memory = core.memory
    fake = fake or FakeProvider()
    core.providers.chat = fake.chat  # type: ignore[method-assign]
    return core, fake


# --------------------------------------------------------------- persistenza
def test_thread_persiste_tra_istanze_e_riprende(tmp_path):
    core, fake = make_core(tmp_path)
    out = core.chat("Parliamo del progetto JARVIS e della scadenza di domani",
                    project="jarvis")
    tid = out["thread_id"]
    assert out["ok"] and out["context_stats"]["messages_used"] == 1
    assert out["budget"]["requests"] == 1

    # Nuova istanza sullo stesso DB (riavvio / altro dispositivo): filo ripreso.
    core2, fake2 = make_core(tmp_path)
    thread = core2.conversation.get_thread(tid, include_messages=True)
    assert thread["project"] == "jarvis"
    assert [m["role"] for m in thread["messages"]] == ["user", "assistant"]
    assert thread["messages"][1]["provider"] == "fake"

    out2 = core2.chat("Continuiamo da dove eravamo rimasti", thread_id=tid)
    assert out2["thread_id"] == tid
    sent = fake2.calls[0]["messages"]
    assert any("progetto JARVIS" in m["content"] for m in sent)  # contesto ripreso
    assert core2.conversation.get_thread(tid)["message_count"] == 4


def test_history_legacy_importata_solo_in_thread_vuoto(tmp_path):
    core, fake = make_core(tmp_path)
    history = [{"role": "user", "content": "Prima domanda vecchia"},
               {"role": "assistant", "content": "Prima risposta vecchia"}]
    out = core.chat("Nuova domanda sul seguito", history=history)
    assert out["context_stats"]["history_imported"] == 2
    # Seconda volta con stessa history: niente duplicati, DB è la verità.
    out2 = core.chat("Ancora avanti", history=history, thread_id=out["thread_id"])
    assert out2["context_stats"]["history_imported"] == 0
    assert core.conversation.get_thread(out["thread_id"])["message_count"] == 6


def test_ricorda_e_saluto_fast_restano_compatibili(tmp_path):
    core, fake = make_core(tmp_path)
    out = core.chat("Ricorda che preferisco risposte brevi")
    assert out["source"] == "memory" and out["thread_id"]
    assert fake.calls == []  # nessun provider per il comando ricorda
    out2 = core.chat("Ciao Jarvis", thread_id=out["thread_id"])
    # Saluto semplice: risposta locale immediata, nessun modello chiamato.
    assert out2["source"] == "locale" and fake.calls == []


# ---------------------------------------------------- contesto entro budget
def test_contesto_entro_budget_con_storico_lungo(tmp_path):
    db = str(tmp_path / "db.sqlite3")
    conv = ConversationEngine(db, MemoryEngine(db), context_token_budget=600,
                              max_context_messages=6)
    thread = conv.create_thread("Lungo", project="jarvis")
    for i in range(60):
        conv.add_message(thread["id"], "user" if i % 2 == 0 else "assistant",
                         f"Messaggio numero {i} " + "parola " * 60)
    conv.add_message(thread["id"], "user", "Ultima domanda corrente?")
    messages, stats = conv.build_context(thread["id"], "Ultima domanda corrente?",
                                         persona=PERSONA, project="jarvis")
    assert stats["messages_used"] <= 6
    assert stats["messages_in_thread"] == 61
    assert stats["tokens_est"] <= 600 + 20  # budget rispettato (stima chars/4)
    sent_text = "\n".join(m["content"] for m in messages)
    assert "Messaggio numero 0 " not in sent_text  # mai tutto lo storico
    assert "Ultima domanda corrente?" in sent_text
    assert estimate_tokens(sent_text) < 61 * 60  # molto meno dello storico intero


def test_memoria_mirata_sopra_soglia_senza_duplicati(tmp_path):
    core, fake = make_core(tmp_path)
    core.memory.add("Andrea preferisce risposte brevi e dirette in italiano",
                    "preference", title="Stile risposte")
    # Duplicato della conversazione corrente: non deve rientrare nel contesto.
    core.memory.add("Andrea: Come preferisce le risposte Andrea in italiano?\n"
                    "JARVIS: Risposta finta, signore.", "conversation")
    out = core.chat("Come preferisce le risposte Andrea in italiano?")
    assert out["context_stats"]["memories_used"] >= 1
    system = fake.calls[0]["messages"][0]["content"]
    assert "preferisce risposte brevi" in system
    assert system.count("Risposta finta") == 0


# ---------------------------------------------------------------- riassunto
def test_riassunto_incrementale_estrattivo_dichiarato(tmp_path):
    db = str(tmp_path / "db.sqlite3")
    conv = ConversationEngine(db, None, summary_threshold=4, summary_keep_recent=2)
    tid = conv.create_thread("Progetto")["id"]
    for i in range(6):
        conv.add_message(tid, "user",
                         f"Ho deciso la scadenza del progetto JARVIS, punto {i}.")
    result = conv.maybe_summarize(tid)
    assert result is not None
    assert result["summary_kind"] == "estrattivo-locale"
    assert "non generato da un LLM" in result["summary"]
    assert "deciso la scadenza" in result["summary"]
    first_up_to = result["summarized_up_to"]
    assert first_up_to == 4  # ultimi 2 messaggi restano verbatim

    for i in range(6, 12):
        conv.add_message(tid, "user", f"Ricordo importante sul progetto, nota {i}.")
    result2 = conv.maybe_summarize(tid)
    assert result2 is not None and result2["summarized_up_to"] > first_up_to
    assert "deciso la scadenza" in result2["summary"]  # incrementale, non azzerato
    assert conv.maybe_summarize(tid) is None  # sotto soglia: niente lavoro inutile


def test_riassunto_con_summarizer_fornito(tmp_path):
    db = str(tmp_path / "db.sqlite3")
    seen = {}

    def summarizer(previous, batch):
        seen["previous"], seen["batch"] = previous, len(batch)
        return "Riassunto dal callable fornito."

    conv = ConversationEngine(db, None, summary_threshold=2, summary_keep_recent=1,
                              summarizer=summarizer)
    tid = conv.create_thread("T")["id"]
    for i in range(4):
        conv.add_message(tid, "user", f"Messaggio {i} del thread.")
    result = conv.maybe_summarize(tid)
    assert result["summary_kind"] == "llm"
    assert result["summary"] == "Riassunto dal callable fornito."
    assert seen["batch"] == 3


# -------------------------------------------------------------------- cache
def test_cache_hit_miss_e_personale_mai_in_cache(tmp_path):
    core, fake = make_core(tmp_path)
    q = "Qual è la capitale della Francia?"
    out1 = core.chat(q)
    out2 = core.chat(q, thread_id=out1["thread_id"])
    assert out1["cached"] is False and out2["cached"] is True
    assert out2["source"] == "cache" and len(fake.calls) == 1  # hit: niente provider
    assert out2["budget"]["cached_hits"] == 1
    assert out2["budget"]["requests"] == 1  # la cache non consuma budget

    # Domanda personale/temporale: mai servita dalla cache.
    p = "Qual è la mia scadenza di domani?"
    core.chat(p, thread_id=out1["thread_id"])
    core.chat(p, thread_id=out1["thread_id"])
    assert len(fake.calls) == 3
    assert ConversationEngine.is_cacheable(p)[0] is False
    assert ConversationEngine.is_cacheable(q)[0] is True


def test_cache_ttl_scadenza(tmp_path):
    now = [1_000_000.0]
    conv = ConversationEngine(str(tmp_path / "db.sqlite3"), None,
                              cache_ttl_seconds=60, clock=lambda: now[0])
    tid = conv.create_thread("T")["id"]
    assert conv.cache_put("Che cos'è un token?", "Un'unità di testo.", tid)
    assert conv.cache_get("che cos'è un token", tid)["content"] == "Un'unità di testo."
    now[0] += 61
    assert conv.cache_get("Che cos'è un token?", tid) is None  # TTL scaduto


# ------------------------------------------------------------------- budget
def test_budget_esaurito_degrada_senza_perdere_thread(tmp_path):
    core, fake = make_core(tmp_path, daily_request_budget=1)
    out1 = core.chat("Prima richiesta sul progetto JARVIS")
    assert out1["ok"] and not out1.get("degraded")
    assert out1["budget"]["warning"] == "100%" and out1["budget"]["exhausted"]

    out2 = core.chat("Seconda richiesta, continuiamo il filo",
                     thread_id=out1["thread_id"])
    assert out2["ok"] and out2["degraded"] is True
    assert out2["source"] == "locale-degradato"
    assert "filo è salvato" in out2["content"]
    assert len(fake.calls) == 1  # provider non chiamato a budget esaurito
    thread = core.conversation.get_thread(out1["thread_id"], include_messages=True)
    assert thread["message_count"] == 4  # niente perso: 2 user + 2 assistant
    assert "Seconda richiesta" in thread["messages"][2]["content"]


def test_budget_warning_80_percento(tmp_path):
    conv = ConversationEngine(str(tmp_path / "db.sqlite3"), None,
                              daily_request_budget=10, daily_token_budget=10**9)
    for _ in range(8):
        status = conv.record_usage(10)
    assert status["warning"] == "80%" and status["exhausted"] is False
    assert conv.status()["budget"]["pct"] == 80.0


def test_provider_giu_degrada_in_locale(tmp_path):
    core, _ = make_core(tmp_path)
    core.providers.chat = lambda *a, **k: {  # type: ignore[method-assign]
        "ok": False, "error": "quota esaurita", "source": "none"}
    out = core.chat("Domanda senza provider disponibile")
    assert out["ok"] and out["degraded"] is True
    assert "provider_error" not in out and "quota" not in str(out)
    assert core.conversation.get_thread(out["thread_id"])["message_count"] == 2


# ----------------------------------------------------------------- attività
def test_attivita_collegate_a_thread_e_progetto(tmp_path):
    core, fake = make_core(tmp_path)
    out = core.chat("Organizziamo il rilascio", project="jarvis")
    tid = out["thread_id"]
    act = core.conversation.create_activity(
        "Pubblicare la nuova versione", project="jarvis", thread_id=tid,
        scadenza="2026-12-25T10:00:00+01:00")
    assert act["thread_id"] == tid and act["scadenza_iso"].startswith("2026-12-25")
    assert [a["id"] for a in core.conversation.list_activities(thread_id=tid)] == [act["id"]]
    assert core.conversation.list_activities(project="jarvis")[0]["title"].startswith("Pubblicare")
    assert core.conversation.list_activities(status="completata") == []

    core.chat("A che punto siamo col rilascio?", thread_id=tid, project="jarvis")
    system = fake.calls[-1]["messages"][0]["content"]
    assert "Attività aperte collegate" in system
    assert "Pubblicare la nuova versione" in system
    assert core.conversation.status()["open_activities"] == 1


# ------------------------------------------------------------------- stream
def test_chat_stream_salva_nel_thread_con_contesto(tmp_path):
    core, _ = make_core(tmp_path)

    def fake_stream(messages, text, task="conversation", channel="voice"):
        yield {"type": "route", "decision": {"task": "fast"}}
        yield {"type": "delta", "content": "In streaming, signore."}
        yield {"type": "done"}

    core.providers.chat_stream = fake_stream  # type: ignore[method-assign]
    chunks = list(core.chat_stream("Dimmi qualcosa in streaming"))
    assert chunks[0]["type"] == "thread" and chunks[0]["source"] == "cloud"
    tid = chunks[0]["thread_id"]
    assert chunks[0]["context_stats"]["messages_used"] == 1
    thread = core.conversation.get_thread(tid, include_messages=True)
    assert [m["role"] for m in thread["messages"]] == ["user", "assistant"]
    assert thread["messages"][1]["content"] == "In streaming, signore."


# ---------------------------------------------------------------------- API
def test_api_threads_activities_conversation_status(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from jarvis.system import api as api_module

    core, fake = make_core(tmp_path)
    monkeypatch.setattr(api_module, "core", core)
    app = FastAPI()
    app.include_router(api_module.router)
    client = TestClient(app)

    created = client.post("/api/system/threads",
                          json={"title": "Rilascio", "project": "jarvis"})
    assert created.status_code == 200
    tid = created.json()["id"]

    chat = client.post("/api/system/chat",
                       json={"text": "Iniziamo il rilascio", "thread_id": tid,
                             "project": "jarvis"})
    assert chat.status_code == 200
    body = chat.json()
    assert body["thread_id"] == tid and "context_stats" in body and "budget" in body

    threads = client.get("/api/system/threads").json()["threads"]
    assert any(t["id"] == tid and t["message_count"] == 2 for t in threads)

    detail = client.get(f"/api/system/threads/{tid}").json()
    assert len(detail["messages"]) == 2 and "summary" in detail
    assert client.get("/api/system/threads/inesistente").status_code == 404

    act = client.post("/api/system/activities",
                      json={"title": "Verificare il deploy", "thread_id": tid,
                            "project": "jarvis", "scadenza": "2026-12-26"})
    assert act.status_code == 200 and act.json()["thread_id"] == tid
    acts = client.get("/api/system/activities", params={"thread_id": tid}).json()
    assert len(acts["activities"]) == 1

    status = client.get("/api/system/conversation/status").json()
    assert status["threads"] >= 1 and status["budget"]["requests"] == 1
    assert "heuristic" in status["cache"]
