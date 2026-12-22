"""Regressioni audit 22-12-2026: stop TTS, VAD/barge-in, canale voce/testo,
allowlist pubblica core, deadline primo token, usage/p95 reali, vision scope.

Tutto isolato: provider finti, DB temporanei, nessuna credenziale/rete/produzione.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from jarvis.system.cloud import CloudProvider, ProviderRouter, QuotaTracker
from jarvis.system.conversation import ConversationEngine
from jarvis.system.core import JarvisCore
from jarvis.system.memory_engine import MemoryEngine

ROOT = Path(__file__).resolve().parents[1]
UI = (ROOT / "jarvis/system/ui.html").read_text(encoding="utf-8")
FORBIDDEN = {"provider", "model", "attempted", "fallback_errors",
             "provider_error", "selection", "attempts", "failover"}


def make_core(tmp_path):
    db = str(tmp_path / "jarvis.sqlite3")
    conv = ConversationEngine(db, MemoryEngine(db))
    core = JarvisCore(db_path=db, audit_path=str(tmp_path / "audit.jsonl"),
                      models_dir=str(tmp_path / "models"), conversation=conv)
    conv.memory = core.memory
    return core


class Fake(CloudProvider):
    def __init__(self, name, events, model="fake-text-1"):
        self.name = name
        self.events = events
        self._model = model

    def configured(self):
        return True

    def model_for(self, task):
        return self._model

    def chat(self, messages, task):
        return {"ok": True, "content": "ok", "provider": self.name,
                "model": self._model, "usage": {"total_tokens": 7}}

    def chat_stream(self, messages, task, timeout_s=None, channel="text"):
        for e in self.events:
            if isinstance(e, Exception):
                raise e
            if isinstance(e, (int, float)):
                time.sleep(e)
                continue
            yield {"type": "delta", "content": e, "provider": self.name,
                   "model": self._model, "streaming": True}


class Local:
    def chat_stream(self, *a, **k):
        raise AssertionError("locale non deve servire")


def router(tmp_path, providers):
    return ProviderRouter(Local(), QuotaTracker(str(tmp_path / "q.sqlite3")),
                          providers=providers)


# ---------------------------------------------------------------- UI: TTS stop
def test_ui_stop_resolves_backend_and_speechsynthesis_waiters():
    # stop() deve risolvere le promise in attesa (onended azzerato / cancel
    # speechSynthesis senza onend), altrimenti playing resta True e la coda
    # successiva non parte mai (secondo loop mai avviato).
    assert "activeResolvers:new Set()" in UI
    assert "registerResolver" in UI
    stop = UI.split("stop(){", 1)[1].split("sample(){", 1)[0]
    assert "resolveActive(false)" in stop
    fallback = UI.split("function speakSentenceFallback", 1)[1].split(
        "function speak(", 1)[0]
    assert "registerResolver" in fallback
    backend = UI.split("async speakBackend", 1)[1].split("stop(){", 1)[0]
    assert "registerResolver" in backend


def test_ui_vad_no_rearm_frame_deadline_and_bargein_aborts_llm():
    arm = UI.split("function armSilenceVAD()", 1)[1].split(
        "function handleTranscript", 1)[0]
    # Niente riarmo a ogni frame: guardia su timer già armato per lo stesso
    # fine-parlato; deadline calcolata dal fine parlato reale, non da adesso.
    assert "vadTimerArmedFor" in arm
    assert "speechEnd=vadLastVoiceAt" in arm.replace(" ", "")
    assert "deadline=speechEnd+wait" in arm.replace(" ", "")
    assert "deadline-performance.now()" in arm.replace(" ", "")
    # Barge-in: cattura il nuovo turno e abortisce la richiesta LLM in corso.
    assert "function interruptForBargeIn" in UI
    barge = UI.split("function interruptForBargeIn", 1)[1].split(
        "function requiredSilenceMs", 1)[0]
    assert "commandMode=true" in barge.replace(" ", "")
    assert "heardFinal=''" in barge.replace(" ", "")
    assert "abortActiveSend" in barge
    send = UI.split("async function send(", 1)[1].split(
        "$('chatForm').onsubmit", 1)[0]
    assert "AbortController" in send and "signal:" in send
    assert "AbortError" in send  # niente fallback non-streaming dopo abort


def test_ui_channel_voice_text_in_stream_and_fallback():
    send = UI.split("async function send(", 1)[1].split(
        "$('chatForm').onsubmit", 1)[0]
    assert send.count("channel:viaVoice?'voice':'text'") >= 2


# ------------------------------------------------------- API/core/router canale
def test_api_and_core_channel_plumbing(tmp_path, monkeypatch):
    from jarvis.system import api as api_module

    assert api_module.ChatIn(text="x").channel == "text"
    assert api_module.ChatIn(text="x", channel="voice").channel == "voice"
    with pytest.raises(Exception):
        api_module.ChatIn(text="x", channel="telefono")

    seen = {}

    class FakeCore:
        def chat(self, text, history, thread_id=None, project=None,
                 channel="text"):
            seen["chat"] = channel
            return {"ok": True, "content": "ok"}

        def chat_stream(self, text, history, thread_id=None, project=None,
                        channel="text"):
            seen["stream"] = channel
            yield {"type": "done"}

    monkeypatch.setattr(api_module, "core", FakeCore())
    api_module.chat(api_module.ChatIn(text="x", channel="voice"))
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI(); app.include_router(api_module.router)
    resp = TestClient(app).post("/api/system/chat/stream",
                                json={"text": "x", "channel": "voice"})
    assert resp.status_code == 200
    assert seen == {"chat": "voice", "stream": "voice"}

    core = make_core(tmp_path)
    channels = []

    def fake_stream(messages, text, task="conversation", channel="text"):
        channels.append(channel)
        yield {"type": "delta", "content": "Risposta, signore.",
               "provider": "fake", "model": "m", "attempted": ["fake"],
               "fallback_errors": []}
        yield {"type": "done", "provider": "fake", "model": "m",
               "attempted": ["fake"], "fallback_errors": []}

    core.providers.chat_stream = fake_stream
    list(core.chat_stream("Dimmi una cosa articolata sul progetto",
                          channel="voice"))
    list(core.chat_stream("Dimmi un'altra cosa articolata sul progetto"))
    assert channels == ["voice", "text"]


# ------------------------------------------------------------- core allowlist
def test_core_chat_public_allowlist(tmp_path):
    core = make_core(tmp_path)
    core.providers.chat = lambda messages, text, task="conversation": {
        "ok": True, "content": "Risposta, signore.", "provider": "groq-free",
        "model": "openai/gpt-oss-20b", "attempted": ["groq-free"],
        "fallback_errors": ["x: 429"], "usage": {"total_tokens": 3}}
    out = core.chat("Elabora una strategia dettagliata per il rilascio")
    assert out["content"] == "Risposta, signore."
    assert not (FORBIDDEN & set(out)), out
    assert "groq" not in str(out) and "gpt-oss" not in str(out)


def test_core_stream_allowlist_done_after_save(tmp_path):
    core = make_core(tmp_path)
    saved_at_done = []

    def fake_stream(messages, text, task="conversation", channel="text"):
        yield {"type": "delta", "content": "In streaming, signore.",
               "provider": "groq-free", "model": "m", "attempted": ["g"],
               "fallback_errors": []}
        yield {"type": "done", "provider": "groq-free", "model": "m",
               "attempted": ["g"], "fallback_errors": [],
               "selection": {"attempts": ["g"]}}

    core.providers.chat_stream = fake_stream
    chunks = []
    for chunk in core.chat_stream("Dimmi qualcosa in streaming articolato"):
        chunks.append(chunk)
        if chunk.get("type") == "done":
            thread = core.conversation.get_thread(
                chunk["thread_id"], include_messages=True)
            saved_at_done.append(
                [m["role"] for m in thread["messages"]])
    assert [c["type"] for c in chunks].count("done") == 1
    assert saved_at_done == [["user", "assistant"]]  # done solo dopo salvataggio
    for chunk in chunks:
        assert not (FORBIDDEN & set(chunk)), chunk
    assert "groq" not in str(chunks)


@pytest.mark.parametrize("events", [[], ["<think>ragiono</think>"],
                                    ["<think>solo pensiero"]])
def test_core_stream_empty_or_think_only_degrades_with_done(tmp_path, events):
    core = make_core(tmp_path)

    def fake_stream(messages, text, task="conversation", channel="text"):
        for e in events:
            yield {"type": "delta", "content": e, "provider": "fake",
                   "model": "m"}
        yield {"type": "done", "provider": "fake", "model": "m"}

    core.providers.chat_stream = fake_stream
    chunks = list(core.chat_stream("Domanda articolata senza risposta utile"))
    content = "".join(c.get("content", "") for c in chunks)
    assert content.strip() and "think" not in content
    assert chunks[-1]["type"] == "done" and chunks[-1].get("degraded")
    thread = core.conversation.get_thread(chunks[-1]["thread_id"],
                                          include_messages=True)
    assert thread["messages"][-1]["role"] == "assistant"
    assert thread["messages"][-1]["content"] == content


def test_core_stream_partial_error_saves_and_emits_done(tmp_path):
    core = make_core(tmp_path)

    def fake_stream(messages, text, task="conversation", channel="text"):
        yield {"type": "delta", "content": "Parte utile, signore.",
               "provider": "fake", "model": "m", "attempted": ["fake"]}
        yield {"type": "error", "error": "boom interno", "partial": True,
               "provider": "fake", "model": "m", "attempted": ["fake"],
               "fallback_errors": ["fake: boom"]}

    core.providers.chat_stream = fake_stream
    chunks = list(core.chat_stream("Domanda articolata con risposta parziale"))
    assert chunks[-1]["type"] == "done" and chunks[-1].get("partial") is True
    for chunk in chunks:
        assert not (FORBIDDEN & set(chunk)), chunk
    thread = core.conversation.get_thread(chunks[-1]["thread_id"],
                                          include_messages=True)
    assert thread["messages"][-1]["content"] == "Parte utile, signore."


# ---------------------------------------------------------------- cloud stream
def test_cloud_first_token_deadline_fallback_pre_emission(tmp_path):
    slow = Fake("groq-free", [0.35, "tardi"])
    fast = Fake("cloudflare-workers-ai", ["Pronto, signore."])
    r = router(tmp_path, [slow, fast])
    started = time.perf_counter()
    chunks = list(r.chat_stream([], "ciao", "conversation", channel="voice",
                                first_token_deadline_ms=60))
    elapsed = time.perf_counter() - started
    assert "".join(c.get("content", "") for c in chunks) == "Pronto, signore."
    assert chunks[-1]["attempted"] == ["groq-free", "cloudflare-workers-ai"]
    assert elapsed < 0.30  # non aspetta il primo token tardivo


def test_cloud_usage_estimated_and_recorded(tmp_path):
    r = router(tmp_path, [Fake("cloudflare-workers-ai", ["Ciao signore, ecco."])])
    msgs = [{"role": "user", "content": "x" * 400}]
    chunks = list(r.chat_stream(msgs, "ciao", "conversation", channel="text"))
    done = chunks[-1]
    assert done["usage"]["total_tokens"] > 100
    assert done["usage"]["estimated"] is True
    usage = r.quota.usage_for("cloudflare-workers-ai")
    assert usage["tokens"] == done["usage"]["total_tokens"]
    assert usage["neurons"] > 0


def test_cloud_p95_real_from_first_token_samples(tmp_path):
    q = QuotaTracker(str(tmp_path / "q.sqlite3"))
    for ms in (100, 200, 300, 400, 1000):
        q.record_attempt("groq-free", "m", task="conversation", ok=True,
                         latency_ms=ms + 50, first_token_ms=ms)
    metric = q.metrics("groq-free")[0]
    assert metric["p95_first_token_ms"] == 1000
    assert metric["p50_first_token_ms"] == 300
    assert metric["first_token_samples"] == 5
    # Senza campioni reali niente p95 inventato da media*1.6.
    r = ProviderRouter(Local(), q, providers=[Fake("sambanova-free", ["ok"])])
    candidates, _, _ = r._stream_candidates("conversation", sensitive=False,
                                            allowlist=None)
    assert candidates[0].p95_ms is None


def test_cloud_vision_scope_only_real_vision_models(tmp_path):
    text_only = Fake("groq-free", ["non vedo"], model="openai/gpt-oss-20b")
    vision = Fake("cloudflare-workers-ai", ["Vedo, signore."],
                  model="@cf/meta/llama-3.2-11b-vision-instruct")
    r = router(tmp_path, [text_only, vision])
    # Anche con priorità più alta, un modello testuale non è un candidato vision.
    r.quota.set_priority("groq-free", 1, task="vision")
    r.quota.set_priority("cloudflare-workers-ai", 2, task="vision")
    chunks = list(r.chat_stream([], "guarda", "vision", channel="text"))
    assert "".join(c.get("content", "") for c in chunks) == "Vedo, signore."
    assert chunks[-1]["attempted"] == ["cloudflare-workers-ai"]
    # Anche il percorso non-streaming non manda immagini a modelli testuali.
    out = r.chat([], "guarda", "vision")
    assert out["ok"] and out["provider"] == "cloudflare-workers-ai"
    assert out["attempted"] == ["cloudflare-workers-ai"]
