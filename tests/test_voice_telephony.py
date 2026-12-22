"""Modulo C: voce (VAD/barge-in/STT/TTS dichiarati) + telefonia AudioSocket.

Collaudo locale completo senza provider: WAV sintetico generato -> frame
AudioSocket -> VAD a turni -> STT/TTS iniettati (interfacce reali) -> Core
finto -> audio di risposta -> persistenza SQLite chiamate/trascrizioni/budget.
Nessun servizio a pagamento, nessuna credenziale Ehiweb.
"""
import hashlib
import json
import socket
import struct
import threading
import time
import urllib.request
import uuid

import pytest

from jarvis.system.telephony import (
    AS_AUDIO, AS_DTMF, AS_HANGUP, AS_UUID, TelephonyEngine,
    encode_frame, parse_frames,
)
from jarvis.system.voice import (
    BargeIn, DeclaredFallbackTTS, EnergyVAD, FasterWhisperSTT, PiperTTS,
    pcm16_to_wav, resample_pcm16, silence_pcm, split_sentences,
    synthetic_speech_wav, voice_capabilities, wav_to_pcm16,
)

CALLER = "+393331234567"


class FakeCore:
    def chat(self, text, thread_id=None, project=None):
        return {"ok": True, "content": f"Ricevuto, signore: {text}. Tutto operativo.",
                "thread_id": thread_id}


def make_engine(tmp_path, monkeypatch, **env):
    monkeypatch.setenv("JARVIS_PHONE_ALLOWLIST", CALLER)
    for key, value in env.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    heard, spoken = [], []

    def fake_stt(pcm: bytes) -> str:
        heard.append(len(pcm))
        return "come sta il progetto JARVIS?"

    def fake_tts(text: str) -> bytes:
        spoken.append(text)
        pcm, _ = wav_to_pcm16(synthetic_speech_wav(0.4, 8000))
        return pcm

    engine = TelephonyEngine(core=FakeCore(), transcribe=fake_stt,
                             synthesize=fake_tts,
                             db_path=tmp_path / "telephony.sqlite3",
                             chunk_pace_seconds=0.001)
    engine.heard, engine.spoken = heard, spoken
    return engine


def read_frames(sock, timeout=5.0, want_audio_bytes=0):
    """Legge frame finché arriva abbastanza audio o scade il timeout/chiusura."""
    sock.settimeout(timeout)
    buffer, frames, audio = b"", [], 0
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            chunk = sock.recv(8192)
        except (socket.timeout, TimeoutError):
            break
        if not chunk:
            break
        buffer += chunk
        got, buffer = parse_frames(buffer)
        frames += got
        audio += sum(len(p) for k, p in got if k == AS_AUDIO)
        if want_audio_bytes and audio >= want_audio_bytes:
            break
        if any(k == AS_HANGUP for k, _ in got):
            break
    return frames


def send_audio(sock, pcm: bytes):
    for i in range(0, len(pcm), 320):
        sock.sendall(encode_frame(AS_AUDIO, pcm[i:i + 320]))


# ---------------------------------------------------------------- voce unit

def test_vad_endpointing_su_silenzio_non_finestra_fissa():
    vad = EnergyVAD(threshold_rms=0.012, silence_seconds=0.8, sample_rate=8000)
    speech, rate = wav_to_pcm16(synthetic_speech_wav(1.0, 8000))
    assert rate == 8000
    events = [vad.feed(speech[i:i + 320]) for i in range(0, len(speech), 320)]
    assert any(e["started"] for e in events) and vad.speaking
    silence = silence_pcm(1.0, 8000)
    events = [vad.feed(silence[i:i + 320]) for i in range(0, len(silence), 320)]
    ended = [e for e in events if e["ended"]]
    assert len(ended) == 1 and ended[0]["speech_seconds"] > 0.5
    assert not vad.speaking


def test_barge_in_e_frasi_progressive():
    barge = BargeIn(threshold_rms=0.02, frames_needed=3)
    loud = struct.pack("<160h", *([6000] * 160))
    assert barge.feed(loud, jarvis_speaking=False) is False
    assert [barge.feed(loud, True) for _ in range(3)] == [False, False, True]
    assert split_sentences("Buonasera, signore. Sistemi online! Procedo?") == [
        "Buonasera, signore.", "Sistemi online!", "Procedo?"]


def test_wav_sintetico_e_resampling():
    wav = synthetic_speech_wav(0.5, 8000)
    pcm, rate = wav_to_pcm16(wav)
    assert rate == 8000 and len(pcm) == 8000  # 0.5s * 8000 * 2 byte
    assert EnergyVAD.rms(pcm) > 0.05  # energia reale, non silenzio
    up = resample_pcm16(pcm, 8000, 16000)
    assert abs(len(up) - len(pcm) * 2) <= 4
    assert wav_to_pcm16(pcm16_to_wav(pcm, 8000))[0] == pcm


def test_stt_tts_fallback_dichiarati_senza_finzione(monkeypatch):
    monkeypatch.delenv("JARVIS_PIPER_MODEL", raising=False)
    piper = PiperTTS()
    assert piper.available is False
    assert piper.synthesize_8k("Buonasera, signore.") is None
    assert "Piper" in piper.status()["fallback"]
    assert DeclaredFallbackTTS().synthesize_8k("x") is None
    stt = FasterWhisperSTT()
    if not stt.available:
        assert stt.transcribe_pcm16(silence_pcm(0.5)) is None
        assert stt.status()["fallback"]
    caps = voice_capabilities()
    assert caps["barge_in"] is True and caps["browser"]["echo_cancellation"] is True


# ------------------------------------------------------- telefonia integrata

def test_audiosocket_turno_completo_e_persistenza(tmp_path, monkeypatch):
    engine = make_engine(tmp_path, monkeypatch,
                         JARVIS_PHONE_PIN_SHA256=None)
    registry = engine.start_caller_registry("127.0.0.1", 0)
    port = int(engine.start_audiosocket("127.0.0.1", 0)["audiosocket"].split(":")[1])
    call_uuid = uuid.uuid4()
    # Caller ID reale: registrazione dal "dialplan" via HTTP locale
    req = urllib.request.Request(
        registry["caller_registry"],
        data=json.dumps({"uuid": str(call_uuid), "caller": "3331234567"}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=3) as resp:
        assert json.loads(resp.read())["caller"] == CALLER

    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    sock.sendall(encode_frame(AS_UUID, call_uuid.bytes))
    greeting = read_frames(sock, want_audio_bytes=1600)  # saluto TTS progressivo
    assert sum(len(p) for k, p in greeting if k == AS_AUDIO) >= 1600
    for _ in range(50):  # le frasi successive arrivano in streaming
        # testo normalizzato per la pronuncia italiana: JARVIS -> Giarvis
        if any("Giarvis in linea" in s for s in engine.spoken):
            break
        read_frames(sock, timeout=0.2, want_audio_bytes=320)
    assert any("Giarvis in linea" in s for s in engine.spoken)

    speech, _ = wav_to_pcm16(synthetic_speech_wav(1.2, 8000))
    send_audio(sock, speech + silence_pcm(1.2, 8000))  # parlato + silenzio VAD
    reply = read_frames(sock, timeout=8, want_audio_bytes=1600)
    assert sum(len(p) for k, p in reply if k == AS_AUDIO) >= 1600
    assert engine.heard and engine.heard[0] > 8000  # turno intero, non 2s fissi
    assert any("Ricevuto, signore" in s for s in engine.spoken)
    sock.sendall(encode_frame(AS_HANGUP))
    sock.close()
    time.sleep(0.4)
    engine.stop()

    status = engine.status()
    assert status["stt_connected"] and status["tts_connected"]
    call = status["calls"][0]
    assert call["caller"] == CALLER and call["authorized"] is True
    assert [t["role"] for t in call["transcript"]] == ["user", "assistant"]
    assert status["calls_today"] == 1 and status["minutes_today"] > 0

    # Budget persistente: nuova istanza sullo stesso SQLite lo ritrova
    engine2 = TelephonyEngine(db_path=tmp_path / "telephony.sqlite3")
    assert engine2.minutes_today() > 0
    assert engine2.store.recent_calls()[0]["caller"] == CALLER
    engine2.store.close()


def test_caller_sconosciuto_e_non_allowlist_rifiutati(tmp_path, monkeypatch):
    engine = make_engine(tmp_path, monkeypatch, JARVIS_PHONE_PIN_SHA256=None)
    port = int(engine.start_audiosocket("127.0.0.1", 0)["audiosocket"].split(":")[1])

    # Nessuna registrazione caller: sconosciuto con allowlist attiva = rifiuto
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    sock.sendall(encode_frame(AS_UUID, uuid.uuid4().bytes))
    frames = read_frames(sock, timeout=6)
    assert any(k == AS_HANGUP for k, _ in frames)
    assert not any(k == AS_AUDIO for k, _ in frames)
    sock.close()

    # Numero noto ma fuori allowlist = rifiuto
    call_uuid = uuid.uuid4()
    engine.register_caller(str(call_uuid), "+390612345678")
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    sock.sendall(encode_frame(AS_UUID, call_uuid.bytes))
    frames = read_frames(sock, timeout=6)
    assert any(k == AS_HANGUP for k, _ in frames)
    sock.close()
    time.sleep(0.4)
    engine.stop()
    reasons = {c["reject_reason"] for c in engine.store.recent_calls()}
    assert reasons == {"caller-sconosciuto", "non-in-allowlist"}


def test_pin_dtmf_applicato_e_tentativi_limitati(tmp_path, monkeypatch):
    engine = make_engine(
        tmp_path, monkeypatch,
        JARVIS_PHONE_PIN_SHA256=hashlib.sha256(b"2468").hexdigest())
    port = int(engine.start_audiosocket("127.0.0.1", 0)["audiosocket"].split(":")[1])

    def call_with_pin(pin: str):
        call_uuid = uuid.uuid4()
        engine.register_caller(str(call_uuid), CALLER)
        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        sock.sendall(encode_frame(AS_UUID, call_uuid.bytes))
        read_frames(sock, want_audio_bytes=800)  # prompt PIN
        for digit in pin:
            sock.sendall(encode_frame(AS_DTMF, digit.encode()))
        return sock

    sock = call_with_pin("2468#")  # PIN giusto -> saluto
    frames = read_frames(sock, timeout=6, want_audio_bytes=800)
    assert sum(len(p) for k, p in frames if k == AS_AUDIO) >= 800
    sock.sendall(encode_frame(AS_HANGUP))
    sock.close()

    sock = call_with_pin("0000#1111#2222#")  # 3 tentativi errati -> chiusura
    frames = read_frames(sock, timeout=6)
    assert any(k == AS_HANGUP for k, _ in frames)
    sock.close()
    time.sleep(0.4)
    engine.stop()
    reasons = [c["reject_reason"] for c in engine.store.recent_calls()]
    assert "pin-errato" in reasons


def test_sip_options_server_locale(tmp_path):
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]

    def reply():
        data, addr = srv.recvfrom(4096)
        assert data.startswith(b"OPTIONS")
        srv.sendto(b"SIP/2.0 200 OK\r\nContent-Length: 0\r\n\r\n", addr)

    threading.Thread(target=reply, daemon=True).start()
    engine = TelephonyEngine(db_path=tmp_path / "t.sqlite3")
    out = engine.sip_options_ping("127.0.0.1", port, timeout=3)
    srv.close()
    if not out["ok"] and "permitted" in out.get("error", ""):
        pytest.skip("UDP non consentito in questo ambiente sandbox")
    assert out["ok"] is True and "200" in out["response"]
    setup = engine.setup_status()
    assert setup["blocked"] and "Ehiweb" in setup["blocked"]  # dichiarato, non finto
