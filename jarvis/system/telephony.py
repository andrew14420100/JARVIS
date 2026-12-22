"""JARVIS Telephony Engine: numero italiano vero via SIP/Asterisk, Core unico.

Architettura: provider SIP (DID +39) -> Asterisk PJSIP in Docker sul server
cloud -> AudioSocket (audio PCM 8 kHz bidirezionale) -> questo modulo ->
STT italiano (Faster-Whisper) -> JarvisCore.chat (stesso thread/memoria dei
client) -> TTS (Piper IT) -> AudioSocket -> chiamante.

Caller ID reale: AudioSocket trasporta solo UUID+audio+DTMF, quindi il
dialplan Asterisk registra ``CALLERID(num)`` prima della connessione con una
POST locale (``/caller``, vedi deploy/asterisk/extensions.conf) e il motore
abbina UUID->numero. Senza numero noto e con allowlist attiva la chiamata
viene rifiutata: mai "sconosciuto" che passa.

Sicurezza/costi di serie: allowlist chiamanti, PIN DTMF (max 3 tentativi),
rate limit, outbound DISABILITATO, tetto minuti/costo giornaliero persistente
su SQLite, durata massima chiamata, nessuna registrazione audio (solo
trascrizione, se abilitata). Turni con VAD a energia (endpointing su
silenzio, non finestre fisse) e barge-in durante la riproduzione TTS.
Nessun acquisto automatico: numero/credenziali Ehiweb restano di Andrea
(docs/TELEFONIA.md); finché mancano, lo stato lo dichiara bloccato.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import select
import socket
import sqlite3
import struct
import threading
import time
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs

from ..voice.italian import (normalize_for_speech_it, silence_pcm16,
                             split_for_streaming)
from .voice import (BargeIn, DeclaredFallbackTTS, EnergyVAD, FasterWhisperSTT,
                    PiperTTS, default_tts, split_sentences)

EHIWEB_PRESET = {
    "provider": "Ehiweb VivaVox Numero Pro",
    "price_note": "2 EUR/mese (scelta Andrea, verificare condizioni attuali)",
    "sip_server": "sip.vivavox.it",
    "sip_port": 5060,
    "transport": "UDP",
    "stun_server": "stun.sip.vivavox.it",
    "stun_port": 3478,
    "username_rule": "username SIP = numero telefonico",
    "codecs_preferred": ["g729", "alaw", "ulaw"],
    "codecs_for_stt_tts": ["alaw", "ulaw"],
    "max_concurrent_calls": 3,
    "number_type": "geografico, prefisso della localita",
    "inbound_only_recommended": True,
    "tls_srtp": "non dichiarati da Ehiweb nei parametri pubblici: UDP, dichiararlo",
}

# AudioSocket (Asterisk): frame = tipo(1B) + lunghezza(2B BE) + payload.
# 0x00 hangup, 0x01 UUID chiamata (16B), 0x03 DTMF (1B ASCII), 0x10 audio slin16.
AS_HANGUP, AS_UUID, AS_DTMF, AS_AUDIO = 0x00, 0x01, 0x03, 0x10
SAMPLE_RATE = 8000
FRAME_BYTES = 320  # 20 ms slin16 @ 8 kHz


def encode_frame(kind: int, payload: bytes = b"") -> bytes:
    return struct.pack(">BH", kind, len(payload)) + payload


def parse_frames(buffer: bytes) -> tuple[list[tuple[int, bytes]], bytes]:
    frames, offset = [], 0
    while len(buffer) - offset >= 3:
        kind, length = struct.unpack(">BH", buffer[offset:offset + 3])
        if len(buffer) - offset < 3 + length:
            break
        frames.append((kind, buffer[offset + 3:offset + 3 + length]))
        offset += 3 + length
    return frames, buffer[offset:]


def _env_list(name: str) -> list[str]:
    return [x.strip() for x in os.environ.get(name, "").split(",") if x.strip()]


def normalize_number(number: str) -> str:
    digits = "".join(c for c in (number or "") if c.isdigit() or c == "+")
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if digits.startswith("3") and len(digits) == 10:  # mobile IT senza prefisso
        digits = "+39" + digits
    return digits


# --------------------------------------------------------------------------
# Persistenza SQLite: chiamate, trascrizioni, budget giornaliero
# --------------------------------------------------------------------------

class CallStore:
    """SQLite locale (budget RAM basso): sopravvive ai riavvii del motore."""

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS calls(
              call_id TEXT PRIMARY KEY, caller TEXT, started_at REAL,
              ended_at REAL, authorized INTEGER DEFAULT 0, reject_reason TEXT,
              barge_ins INTEGER DEFAULT 0, minutes REAL DEFAULT 0,
              cost_eur REAL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS transcripts(
              id INTEGER PRIMARY KEY AUTOINCREMENT, call_id TEXT, role TEXT,
              content TEXT, ts REAL);
            CREATE TABLE IF NOT EXISTS budget(
              day TEXT PRIMARY KEY, minutes REAL DEFAULT 0,
              cost_eur REAL DEFAULT 0, calls INTEGER DEFAULT 0);
            """)

    def call_started(self, call_id: str, caller: str, started_at: float) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO calls(call_id,caller,started_at) VALUES(?,?,?)",
                (call_id, caller, started_at))

    def call_ended(self, session: "CallSession", cost_per_minute: float,
                   reject_reason: str | None = None) -> None:
        minutes = session.minutes
        cost = round(minutes * cost_per_minute, 4)
        day = time.strftime("%Y-%m-%d", time.gmtime(session.started_at))
        with self._lock, self._conn:
            self._conn.execute(
                """INSERT INTO calls(call_id,caller,started_at,ended_at,authorized,
                     reject_reason,barge_ins,minutes,cost_eur)
                   VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(call_id) DO UPDATE SET caller=excluded.caller,
                     ended_at=excluded.ended_at, authorized=excluded.authorized,
                     reject_reason=excluded.reject_reason,
                     barge_ins=excluded.barge_ins, minutes=excluded.minutes,
                     cost_eur=excluded.cost_eur""",
                (session.call_id, session.caller, session.started_at, session.ended_at,
                 int(session.authorized), reject_reason, session.barge_ins, minutes, cost))
            self._conn.execute(
                """INSERT INTO budget(day,minutes,cost_eur,calls) VALUES(?,?,?,1)
                   ON CONFLICT(day) DO UPDATE SET minutes=minutes+excluded.minutes,
                     cost_eur=cost_eur+excluded.cost_eur, calls=calls+1""",
                (day, minutes, cost))

    def add_transcript(self, call_id: str, role: str, content: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO transcripts(call_id,role,content,ts) VALUES(?,?,?,?)",
                (call_id, role, content, time.time()))

    def usage_today(self) -> dict:
        day = time.strftime("%Y-%m-%d", time.gmtime())
        with self._lock:
            row = self._conn.execute(
                "SELECT minutes,cost_eur,calls FROM budget WHERE day=?", (day,)).fetchone()
        return {"day": day, "minutes": row["minutes"] if row else 0.0,
                "cost_eur": row["cost_eur"] if row else 0.0,
                "calls": row["calls"] if row else 0}

    def recent_calls(self, limit: int = 20, with_transcript: bool = True) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM calls ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                item = dict(r)
                item["authorized"] = bool(item["authorized"])
                item["minutes"] = round(item["minutes"] or 0, 2)
                if with_transcript:
                    item["transcript"] = [dict(t) for t in self._conn.execute(
                        "SELECT role,content,ts FROM transcripts WHERE call_id=? ORDER BY id",
                        (r["call_id"],))]
                out.append(item)
            return out

    def close(self) -> None:
        with self._lock:
            self._conn.close()


@dataclass
class CallSession:
    call_id: str
    caller: str
    started_at: float = field(default_factory=time.time)
    authorized: bool = False
    pin_buffer: str = ""
    pin_attempts: int = 0
    transcript: list[dict] = field(default_factory=list)
    speaking: bool = False
    barge_ins: int = 0
    ended_at: float | None = None
    reject_reason: str | None = None
    persisted: bool = False

    @property
    def minutes(self) -> float:
        return ((self.ended_at or time.time()) - self.started_at) / 60.0


class _ConnIO:
    """Buffer frame AudioSocket con lettura a timeout (per barge-in/DTMF)."""

    def __init__(self, conn: socket.socket):
        self.conn = conn
        self.buffer = b""
        self.pending: list[tuple[int, bytes]] = []

    def poll(self, timeout: float) -> list[tuple[int, bytes]]:
        """Frame disponibili entro timeout; [] se nessuno; solleva su chiusura."""
        if self.pending:
            out, self.pending = self.pending, []
            return out
        ready, _, _ = select.select([self.conn], [], [], timeout)
        if not ready:
            return []
        chunk = self.conn.recv(8192)
        if not chunk:
            raise ConnectionError("AudioSocket chiuso da Asterisk")
        self.buffer += chunk
        frames, self.buffer = parse_frames(self.buffer)
        return frames

    def send_audio(self, pcm: bytes) -> None:
        for i in range(0, len(pcm), FRAME_BYTES):
            self.conn.sendall(encode_frame(AS_AUDIO, pcm[i:i + FRAME_BYTES]))

    def hangup(self) -> None:
        try:
            self.conn.sendall(encode_frame(AS_HANGUP))
        except OSError:
            pass


class TelephonyEngine:
    def __init__(self, core=None, transcribe: Callable[[bytes], str] | None = None,
                 synthesize: Callable[[str], bytes] | None = None,
                 db_path: str | Path | None = None,
                 stt: FasterWhisperSTT | None = None,
                 tts: PiperTTS | DeclaredFallbackTTS | None = None,
                 chunk_pace_seconds: float = 0.02):
        self.core = core
        # STT/TTS reali di serie (lazy): faster-whisper + Piper se presenti,
        # fallback dichiarato altrimenti. Callable iniettati = override/test.
        self.stt = stt or FasterWhisperSTT()
        self.tts = tts or default_tts()
        self._transcribe_override = transcribe
        self._synthesize_override = synthesize
        self.chunk_pace = chunk_pace_seconds
        self.allowlist = [normalize_number(n) for n in _env_list("JARVIS_PHONE_ALLOWLIST")]
        self.pin_hash = os.environ.get("JARVIS_PHONE_PIN_SHA256", "")
        self.allow_anonymous = os.environ.get("JARVIS_PHONE_ALLOW_ANONYMOUS", "0") in ("1", "true")
        self.outbound_enabled = os.environ.get("JARVIS_PHONE_OUTBOUND", "0") in ("1", "true")
        self.max_minutes_day = float(os.environ.get("JARVIS_PHONE_MAX_MINUTES_DAY", "60"))
        self.max_call_minutes = float(os.environ.get("JARVIS_PHONE_MAX_CALL_MINUTES", "15"))
        self.max_calls_hour = int(os.environ.get("JARVIS_PHONE_MAX_CALLS_HOUR", "10"))
        self.cost_per_minute = float(os.environ.get("JARVIS_PHONE_COST_PER_MINUTE_EUR", "0.01"))
        self.budget_eur_day = float(os.environ.get("JARVIS_PHONE_BUDGET_EUR_DAY", "1.00"))
        self.transcribe_enabled = os.environ.get("JARVIS_PHONE_TRANSCRIPT", "1") in ("1", "true")
        self.record_audio = False  # mai registrazione audio predefinita
        if db_path is None:
            db_path = os.environ.get("JARVIS_PHONE_DB") or str(
                Path(os.environ.get("JARVIS_DATA_DIR", "data")) / "telephony.sqlite3")
        self.store = CallStore(db_path)
        self.calls: list[CallSession] = []
        self._caller_registry: dict[str, tuple[str, float]] = {}
        self._lock = threading.RLock()
        self._server: socket.socket | None = None
        self._registry_server: ThreadingHTTPServer | None = None
        self._stop = threading.Event()

    # --- STT/TTS collegati (interfacce dichiarate) ---
    @property
    def stt_connected(self) -> bool:
        return self._transcribe_override is not None or self.stt.available

    @property
    def tts_connected(self) -> bool:
        return self._synthesize_override is not None or self.tts.available

    def transcribe_pcm(self, pcm: bytes) -> Optional[str]:
        if self._transcribe_override is not None:
            return self._transcribe_override(pcm)
        return self.stt.transcribe_pcm16(pcm, SAMPLE_RATE)

    def synthesize_pcm(self, text: str) -> Optional[bytes]:
        """PCM16 8 kHz pronto AudioSocket, o None se TTS assente (dichiarato)."""
        if self._synthesize_override is not None:
            return self._synthesize_override(text)
        return self.tts.synthesize_8k(text)

    # --- caller ID reale da Asterisk (registro UUID -> numero) ---
    def register_caller(self, call_uuid: str, caller: str) -> dict:
        number = normalize_number(caller)
        with self._lock:
            self._caller_registry[str(call_uuid)] = (number, time.time())
            # pulizia voci vecchie (>10 min): registro piccolo, niente leak
            cutoff = time.time() - 600
            self._caller_registry = {k: v for k, v in self._caller_registry.items()
                                     if v[1] > cutoff}
        return {"ok": True, "uuid": str(call_uuid), "caller": number}

    def _lookup_caller(self, call_uuid: str, wait_seconds: float = 2.0) -> str | None:
        deadline = time.time() + wait_seconds
        while True:
            with self._lock:
                hit = self._caller_registry.pop(str(call_uuid), None)
            if hit:
                return hit[0]
            if time.time() >= deadline:
                return None
            time.sleep(0.05)

    def start_caller_registry(self, host: str = "127.0.0.1", port: int = 9093) -> dict:
        """Endpoint locale chiamato dal dialplan: POST /caller uuid+caller."""
        engine = self
        token = os.environ.get("JARVIS_PHONE_REGISTRY_TOKEN", "")

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # niente numeri nei log
                pass

            def do_POST(self):
                if self.path.rstrip("/") != "/caller":
                    return self._reply(404, {"ok": False})
                if token and not secrets.compare_digest(
                        self.headers.get("X-Jarvis-Token", ""), token):
                    return self._reply(403, {"ok": False, "error": "token"})
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                try:
                    data = json.loads(body or b"{}")
                except json.JSONDecodeError:
                    data = {k: v[0] for k, v in parse_qs(body.decode(errors="replace")).items()}
                if not data.get("uuid") or not data.get("caller"):
                    return self._reply(400, {"ok": False, "error": "uuid/caller mancanti"})
                self._reply(200, engine.register_caller(data["uuid"], data["caller"]))

            def _reply(self, code: int, payload: dict):
                raw = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self._registry_server = ThreadingHTTPServer((host, port), Handler)
        threading.Thread(target=self._registry_server.serve_forever, daemon=True,
                         name="jarvis-caller-registry").start()
        return {"ok": True, "caller_registry": f"http://{host}:{self._registry_server.server_port}/caller"}

    # --- autorizzazione / anti-spam / costi ---
    def authorize_caller(self, caller: str) -> dict:
        number = normalize_number(caller)
        recent = [c for c in self.calls
                  if c.caller == number and time.time() - c.started_at < 3600]
        if len(recent) >= self.max_calls_hour:
            return {"ok": False, "reason": "rate-limit", "caller": number}
        if self.allowlist and number not in self.allowlist:
            return {"ok": False, "reason": "non-in-allowlist", "caller": number}
        if not self.allowlist and not self.pin_hash and not self.allow_anonymous:
            return {"ok": False, "reason": "allowlist-e-pin-non-configurati",
                    "caller": number}
        if self.minutes_today() >= self.max_minutes_day:
            return {"ok": False, "reason": "tetto-minuti-giornaliero", "caller": number}
        if self.cost_today_eur() >= self.budget_eur_day:
            return {"ok": False, "reason": "budget-giornaliero", "caller": number}
        return {"ok": True, "caller": number, "pin_required": bool(self.pin_hash)}

    def check_pin(self, session: CallSession, digit: str) -> bool:
        if not self.pin_hash:
            session.authorized = True
            return True
        if digit == "#":
            digest = hashlib.sha256(session.pin_buffer.encode()).hexdigest()
            session.authorized = secrets.compare_digest(digest, self.pin_hash)
            session.pin_buffer = ""
            if not session.authorized:
                session.pin_attempts += 1
            return session.authorized
        if digit.isdigit() and len(session.pin_buffer) < 12:
            session.pin_buffer += digit
        return False

    def minutes_today(self) -> float:
        active = sum(c.minutes for c in self.calls if c.ended_at is None)
        return self.store.usage_today()["minutes"] + active

    def cost_today_eur(self) -> float:
        active = sum(c.minutes for c in self.calls if c.ended_at is None)
        return round(self.store.usage_today()["cost_eur"]
                     + active * self.cost_per_minute, 4)

    def outbound_call(self, number: str, authorized: bool = False) -> dict:
        if not self.outbound_enabled:
            return {"ok": False, "error": "Chiamate in uscita disabilitate di serie, signore."}
        if not authorized:
            return {"ok": False, "error": "Chiamata in uscita richiede autorizzazione esplicita."}
        return {"ok": False, "error": "Originate Asterisk da collegare col provider scelto."}

    # --- conversazione: stesso thread/memoria dei client ---
    def handle_utterance(self, session: CallSession, text: str) -> str:
        if not session.authorized and self.pin_hash:
            return "Inserisca il PIN seguito da cancelletto, signore."
        if self.transcribe_enabled:
            session.transcript.append({"role": "user", "content": text, "ts": time.time()})
            self.store.add_transcript(session.call_id, "user", text)
        if self.core is None:
            reply = "Core non collegato, signore."
        else:
            out = self.core.chat(text, thread_id=f"phone-{session.caller}",
                                 project="telefonia")
            reply = out.get("content") or out.get("error") or "Nessuna risposta, signore."
        if self.transcribe_enabled:
            session.transcript.append({"role": "assistant", "content": reply, "ts": time.time()})
            self.store.add_transcript(session.call_id, "assistant", reply)
        return reply

    def note_audio_while_speaking(self, session: CallSession, pcm: bytes,
                                  threshold: int = 800) -> bool:
        """Barge-in: energia audio sopra soglia mentre JARVIS parla = interruzione."""
        if not session.speaking or len(pcm) < 2:
            return False
        samples = struct.unpack(f"<{len(pcm) // 2}h", pcm[:len(pcm) // 2 * 2])
        energy = sum(abs(s) for s in samples) / max(1, len(samples))
        if energy > threshold:
            session.speaking = False
            session.barge_ins += 1
            return True
        return False

    # --- server AudioSocket ---
    def start_audiosocket(self, host: str = "127.0.0.1", port: int = 9092) -> dict:
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind((host, port))
        self._server.listen(5)
        self._server.settimeout(1.0)
        threading.Thread(target=self._accept_loop, daemon=True,
                         name="jarvis-audiosocket").start()
        return {"ok": True, "audiosocket": f"{host}:{self._server.getsockname()[1]}"}

    def stop(self) -> None:
        self._stop.set()
        if self._server:
            self._server.close()
            self._server = None
        if self._registry_server:
            self._registry_server.shutdown()
            self._registry_server = None

    def _accept_loop(self) -> None:
        while not self._stop.is_set() and self._server:
            try:
                conn, _ = self._server.accept()
            except (socket.timeout, OSError):
                continue
            threading.Thread(target=self._handle_conn, args=(conn,),
                             daemon=True).start()

    def _speak(self, io_: _ConnIO, session: CallSession, text: str) -> tuple[bool, bytes]:
        """TTS progressivo per frasi, chunk 20 ms, barge-in in riproduzione.

        Ritorna (interrotto, audio_iniziale_del_prossimo_turno).
        """
        interrupted, seed = False, b""
        barge = BargeIn(threshold_rms=0.02, frames_needed=3)
        session.speaking = True
        try:
            # Frasi normalizzate in italiano con pausa prosodica esplicita:
            # al telefono (8 kHz) le pause contano più che in locale.
            chunks = split_for_streaming(normalize_for_speech_it(text)) or []
            for chunk in chunks:
                pcm = self.synthesize_pcm(chunk.text)
                if not pcm:
                    continue  # TTS assente: dichiarato in status, nessuna finzione
                if chunk.pause_after_ms:
                    pcm = pcm + silence_pcm16(chunk.pause_after_ms, SAMPLE_RATE)
                for i in range(0, len(pcm), FRAME_BYTES):
                    io_.conn.sendall(encode_frame(AS_AUDIO, pcm[i:i + FRAME_BYTES]))
                    if self.chunk_pace:
                        time.sleep(self.chunk_pace)
                    for kind, payload in io_.poll(0):
                        if kind == AS_AUDIO:
                            seed += payload
                            if barge.feed(payload, True):
                                interrupted = True
                        elif kind == AS_DTMF:
                            io_.pending.append((kind, payload))
                        elif kind == AS_HANGUP:
                            raise ConnectionError("hangup durante TTS")
                    if interrupted:
                        session.barge_ins += 1
                        return True, seed
            return False, seed
        finally:
            session.speaking = False

    def _handle_conn(self, conn: socket.socket) -> None:
        session = CallSession(call_id=uuid.uuid4().hex[:12], caller="sconosciuto")
        io_ = _ConnIO(conn)
        seed_audio = b""
        try:
            # 1) UUID AudioSocket -> caller ID registrato dal dialplan
            deadline = time.time() + 5
            while time.time() < deadline:
                frames = io_.poll(0.25)
                uuids = [p for k, p in frames if k == AS_UUID and len(p) == 16]
                io_.pending += [(k, p) for k, p in frames if k != AS_UUID]
                if uuids:
                    session.call_id = str(uuid.UUID(bytes=uuids[0]))
                    break
            caller = self._lookup_caller(session.call_id)
            if caller:
                session.caller = caller
            with self._lock:
                self.calls.append(session)
            self.store.call_started(session.call_id, session.caller, session.started_at)

            # 2) Allowlist/budget applicati subito, anche a caller sconosciuto
            if caller is None and self.allowlist:
                session.reject_reason = "caller-sconosciuto"
            else:
                auth = self.authorize_caller(session.caller)
                if not auth["ok"]:
                    session.reject_reason = auth["reason"]
            if session.reject_reason:
                io_.hangup()
                return
            if not self.pin_hash:
                session.authorized = True

            # 3) PIN DTMF se richiesto (prompt vocale se TTS disponibile)
            if not session.authorized:
                _, seed_audio = self._speak(
                    io_, session, "Buonasera, signore. Inserisca il PIN seguito da cancelletto.")
                pin_deadline = time.time() + 30
                while not session.authorized and time.time() < pin_deadline:
                    if session.pin_attempts >= 3:
                        session.reject_reason = "pin-errato"
                        io_.hangup()
                        return
                    for kind, payload in io_.poll(0.25):
                        if kind == AS_HANGUP:
                            return
                        if kind == AS_DTMF and payload:
                            self.check_pin(session, chr(payload[0]))
                if not session.authorized:
                    session.reject_reason = "pin-timeout"
                    io_.hangup()
                    return

            # 4) Saluto + conversazione a turni VAD
            _, seed = self._speak(io_, session,
                                  "Buonasera, signore. JARVIS in linea. Mi dica pure.")
            seed_audio += seed
            self._conversation_loop(io_, session, seed_audio)
        except (ConnectionError, OSError):
            pass
        finally:
            session.ended_at = time.time()
            if not session.persisted:
                session.persisted = True
                try:
                    self.store.call_ended(session, self.cost_per_minute,
                                          session.reject_reason)
                except sqlite3.Error:
                    pass
            conn.close()

    def _conversation_loop(self, io_: _ConnIO, session: CallSession,
                           seed_audio: bytes = b"") -> None:
        vad = EnergyVAD(threshold_rms=0.012, silence_seconds=0.8,
                        sample_rate=SAMPLE_RATE)
        utterance = bytearray()
        preroll = bytearray()  # ultimi ~300 ms prima dell'inizio parlato
        max_call_seconds = min(self.max_call_minutes,
                               max(0.0, self.max_minutes_day - self.minutes_today())) * 60
        started = time.time()

        def feed_audio(payload: bytes) -> bool:
            """True se un turno è completo e va processato."""
            nonlocal utterance, preroll
            event = vad.feed(payload)
            if event["started"]:
                utterance = bytearray(preroll) + payload
            elif vad.speaking:
                utterance += payload
            else:
                preroll = (preroll + payload)[-FRAME_BYTES * 15:]
            if event["ended"] and event.get("speech_seconds", 0) >= 0.3:
                return True
            if len(utterance) >= SAMPLE_RATE * 2 * 30:  # turno max 30 s
                return True
            return False

        pending = [seed_audio[i:i + FRAME_BYTES]
                   for i in range(0, len(seed_audio), FRAME_BYTES)]
        while not self._stop.is_set():
            if time.time() - started > max_call_seconds:
                self._speak(io_, session,
                            "Devo chiudere per il tetto minuti di oggi, signore. A presto.")
                io_.hangup()
                return
            if pending:
                frames = [(AS_AUDIO, p) for p in pending]
                pending = []
            else:
                frames = io_.poll(0.25)
            for kind, payload in frames:
                if kind == AS_HANGUP:
                    return
                if kind == AS_DTMF and payload:
                    continue  # DTMF in conversazione: ignorato (PIN già superato)
                if kind != AS_AUDIO or not feed_audio(payload):
                    continue
                pcm, utterance = bytes(utterance), bytearray()
                vad.reset()
                text = (self.transcribe_pcm(pcm) or "").strip()
                if not text:
                    continue
                reply = self.handle_utterance(session, text)
                interrupted, seed = self._speak(io_, session, reply)
                if seed:
                    pending = [seed[i:i + FRAME_BYTES]
                               for i in range(0, len(seed), FRAME_BYTES)]

    # --- stato / setup / test SIP ---
    def setup_status(self) -> dict:
        """Stato configurazione Ehiweb senza mai esporre la password SIP."""
        number = os.environ.get("JARVIS_PHONE_NUMBER", "")
        username = os.environ.get("SIP_USERNAME", "") or number
        ready = bool(number and username and os.environ.get("SIP_PASSWORD"))
        return {
            "preset": EHIWEB_PRESET,
            "fields": {
                "number": number or None,
                "sip_username": username or None,
                "sip_password_configured": bool(os.environ.get("SIP_PASSWORD")),
                "sip_server": os.environ.get("SIP_SERVER", EHIWEB_PRESET["sip_server"]),
            },
            "ready_for_registration_test": ready,
            "blocked": None if ready else
            "Credenziali/numero Ehiweb di Andrea non ancora attivi sul server "
            "(ordini Numero Pro in attivazione, documento richiesto): "
            "telefonia pronta lato JARVIS, bloccata lato provider. "
            "Nessun servizio a pagamento attivato automaticamente.",
            "secret_rule": "Password SIP solo in .env/secret store del server: mai chat, repo o log.",
            "outbound_enabled": self.outbound_enabled,
            "allowlist_count": len(self.allowlist),
            "pin_required": bool(self.pin_hash),
            "budget_eur_day": self.budget_eur_day,
        }

    def sip_options_ping(self, server: str | None = None, port: int = 5060,
                         timeout: float = 5.0) -> dict:
        """Test registrazione leggero: SIP OPTIONS UDP verso il registrar Ehiweb."""
        host = server or os.environ.get("SIP_SERVER", EHIWEB_PRESET["sip_server"])
        call_id = uuid.uuid4().hex
        request = (
            f"OPTIONS sip:{host} SIP/2.0\r\n"
            f"Via: SIP/2.0/UDP 127.0.0.1:5060;branch=z9hG4bK{call_id[:8]}\r\n"
            f"From: <sip:jarvis@{host}>;tag={call_id[:8]}\r\n"
            f"To: <sip:{host}>\r\nCall-ID: {call_id}\r\nCSeq: 1 OPTIONS\r\n"
            "Contact: <sip:jarvis@127.0.0.1:5060>\r\nMax-Forwards: 70\r\n"
            "Content-Length: 0\r\n\r\n").encode()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(timeout)
                sock.sendto(request, (host, port))
                data, _ = sock.recvfrom(4096)
            first = data.decode(errors="replace").splitlines()[0] if data else ""
            return {"ok": first.startswith("SIP/2.0"), "server": host, "port": port,
                    "response": first}
        except OSError as exc:
            return {"ok": False, "server": host, "port": port, "error": str(exc)}

    def status(self) -> dict:
        usage = self.store.usage_today()
        return {
            "engine": "Asterisk PJSIP + AudioSocket -> STT -> JarvisCore -> TTS",
            "number_configured": bool(os.environ.get("JARVIS_PHONE_NUMBER")),
            "number": os.environ.get("JARVIS_PHONE_NUMBER", "") or None,
            "allowlist_count": len(self.allowlist),
            "pin_required": bool(self.pin_hash),
            "allow_anonymous": self.allow_anonymous,
            "outbound_enabled": self.outbound_enabled,
            "record_audio": self.record_audio,
            "transcript_enabled": self.transcribe_enabled,
            "stt_connected": self.stt_connected,
            "tts_connected": self.tts_connected,
            "stt": self.stt.status(),
            "tts": self.tts.status(),
            "vad": "energia adattiva, endpointing silenzio 0.8s, turno max 30s",
            "barge_in": True,
            "caller_id": "registro locale dialplan Asterisk (UUID->CALLERID)",
            "db_path": self.store.db_path,
            "minutes_today": round(self.minutes_today(), 4),
            "max_minutes_day": self.max_minutes_day,
            "max_call_minutes": self.max_call_minutes,
            "cost_today_eur_est": self.cost_today_eur(),
            "budget_eur_day": self.budget_eur_day,
            "calls_today": usage["calls"],
            "calls": self.store.recent_calls(
                20, with_transcript=self.transcribe_enabled),
            "honesty": ("Numero +39 reale richiede provider SIP a pagamento e documenti: "
                        "nessun acquisto automatico. Credenziali Ehiweb di Andrea "
                        "bloccate finché non le inserisce sul server. Vedi docs/TELEFONIA.md."),
        }
