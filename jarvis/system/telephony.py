"""JARVIS Telephony Engine: numero italiano vero via SIP/Asterisk, Core unico.

Architettura: provider SIP (DID +39) -> Asterisk PJSIP in Docker sul server
cloud -> AudioSocket (audio PCM 8 kHz bidirezionale) -> questo modulo ->
STT italiano -> JarvisCore.chat (stesso thread/memoria/agenti dei client)
-> TTS -> AudioSocket -> chiamante. Barge-in: se Andrea parla mentre JARVIS
parla, la riproduzione si interrompe.

Sicurezza/costi di serie: allowlist chiamanti, PIN DTMF, rate limit,
outbound DISABILITATO, tetto minuti/costo, nessuna registrazione audio
(solo trascrizione nel thread, se abilitata). Nessun acquisto automatico:
il numero si attiva solo con Andrea (docs/TELEFONIA.md).
"""
from __future__ import annotations

import hashlib
import os
import secrets
import socket
import struct
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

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


@dataclass
class CallSession:
    call_id: str
    caller: str
    started_at: float = field(default_factory=time.time)
    authorized: bool = False
    pin_buffer: str = ""
    transcript: list[dict] = field(default_factory=list)
    speaking: bool = False
    barge_ins: int = 0
    ended_at: float | None = None

    @property
    def minutes(self) -> float:
        return ((self.ended_at or time.time()) - self.started_at) / 60.0


class TelephonyEngine:
    def __init__(self, core=None, transcribe: Callable[[bytes], str] | None = None,
                 synthesize: Callable[[str], bytes] | None = None):
        self.core = core
        self.transcribe = transcribe      # STT italiano streaming (Faster-Whisper locale)
        self.synthesize = synthesize      # TTS voce JARVIS (CosyVoice locale)
        self.allowlist = [normalize_number(n) for n in _env_list("JARVIS_PHONE_ALLOWLIST")]
        self.pin_hash = os.environ.get("JARVIS_PHONE_PIN_SHA256", "")
        self.outbound_enabled = os.environ.get("JARVIS_PHONE_OUTBOUND", "0") in ("1", "true")
        self.max_minutes_day = float(os.environ.get("JARVIS_PHONE_MAX_MINUTES_DAY", "60"))
        self.max_calls_hour = int(os.environ.get("JARVIS_PHONE_MAX_CALLS_HOUR", "10"))
        self.cost_per_minute = float(os.environ.get("JARVIS_PHONE_COST_PER_MINUTE_EUR", "0.01"))
        self.budget_eur_day = float(os.environ.get("JARVIS_PHONE_BUDGET_EUR_DAY", "1.00"))
        self.transcribe_enabled = os.environ.get("JARVIS_PHONE_TRANSCRIPT", "1") in ("1", "true")
        self.record_audio = False  # mai registrazione audio predefinita
        self.calls: list[CallSession] = []
        self._lock = threading.RLock()
        self._server: socket.socket | None = None
        self._stop = threading.Event()

    # --- autorizzazione / anti-spam / costi ---
    def authorize_caller(self, caller: str) -> dict:
        number = normalize_number(caller)
        recent = [c for c in self.calls
                  if c.caller == number and time.time() - c.started_at < 3600]
        if len(recent) >= self.max_calls_hour:
            return {"ok": False, "reason": "rate-limit", "caller": number}
        if self.allowlist and number not in self.allowlist:
            return {"ok": False, "reason": "non-in-allowlist", "caller": number}
        if self.minutes_today() >= self.max_minutes_day:
            return {"ok": False, "reason": "tetto-minuti-giornaliero", "caller": number}
        if self.cost_today_eur() >= self.budget_eur_day:
            return {"ok": False, "reason": "budget-giornaliero", "caller": number}
        return {"ok": True, "caller": number,
                "pin_required": bool(self.pin_hash)}

    def check_pin(self, session: CallSession, digit: str) -> bool:
        if not self.pin_hash:
            session.authorized = True
            return True
        if digit == "#":
            digest = hashlib.sha256(session.pin_buffer.encode()).hexdigest()
            session.authorized = secrets.compare_digest(digest, self.pin_hash)
            session.pin_buffer = ""
            return session.authorized
        if digit.isdigit() and len(session.pin_buffer) < 12:
            session.pin_buffer += digit
        return False

    def minutes_today(self) -> float:
        today = time.strftime("%Y-%m-%d", time.gmtime())
        return sum(c.minutes for c in self.calls
                   if time.strftime("%Y-%m-%d", time.gmtime(c.started_at)) == today)

    def cost_today_eur(self) -> float:
        return round(self.minutes_today() * self.cost_per_minute, 4)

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
        if self.core is None:
            reply = "Core non collegato, signore."
        else:
            out = self.core.chat(text, thread_id=f"phone-{session.caller}",
                                 project="telefonia")
            reply = out.get("content") or out.get("error") or "Nessuna risposta, signore."
        if self.transcribe_enabled:
            session.transcript.append({"role": "assistant", "content": reply, "ts": time.time()})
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
        return {"ok": True, "audiosocket": f"{host}:{port}"}

    def _accept_loop(self) -> None:
        while not self._stop.is_set() and self._server:
            try:
                conn, _ = self._server.accept()
            except (socket.timeout, OSError):
                continue
            threading.Thread(target=self._handle_conn, args=(conn,),
                             daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        session = CallSession(call_id=uuid.uuid4().hex[:12], caller="sconosciuto")
        with self._lock:
            self.calls.append(session)
        buffer, audio = b"", bytearray()
        try:
            while not self._stop.is_set():
                chunk = conn.recv(8192)
                if not chunk:
                    break
                buffer += chunk
                frames, buffer = parse_frames(buffer)
                for kind, payload in frames:
                    if kind == AS_HANGUP:
                        return
                    if kind == AS_UUID and len(payload) == 16:
                        session.call_id = str(uuid.UUID(bytes=payload))
                    elif kind == AS_DTMF and payload:
                        self.check_pin(session, chr(payload[0]))
                    elif kind == AS_AUDIO:
                        if self.note_audio_while_speaking(session, payload):
                            audio.clear()  # barge-in: scarta coda, ascolta Andrea
                        audio += payload
                        if len(audio) >= 16000 * 2:  # ~2s a 8kHz slin16: turno STT
                            self._turn(conn, session, bytes(audio))
                            audio.clear()
        finally:
            session.ended_at = time.time()
            conn.close()

    def _turn(self, conn: socket.socket, session: CallSession, pcm: bytes) -> None:
        if self.transcribe is None:
            return  # STT non collegato: dichiarato in status, nessuna finzione
        text = (self.transcribe(pcm) or "").strip()
        if not text:
            return
        reply = self.handle_utterance(session, text)
        if self.synthesize is not None:
            session.speaking = True
            try:
                conn.sendall(encode_frame(AS_AUDIO, self.synthesize(reply)))
            finally:
                session.speaking = False

    def setup_status(self) -> dict:
        """Stato configurazione Ehiweb senza mai esporre la password SIP."""
        number = os.environ.get("JARVIS_PHONE_NUMBER", "")
        username = os.environ.get("SIP_USERNAME", "") or number
        return {
            "preset": EHIWEB_PRESET,
            "fields": {
                "number": number or None,
                "sip_username": username or None,
                "sip_password_configured": bool(os.environ.get("SIP_PASSWORD")),
                "sip_server": os.environ.get("SIP_SERVER", EHIWEB_PRESET["sip_server"]),
            },
            "ready_for_registration_test": bool(number and username
                                                and os.environ.get("SIP_PASSWORD")),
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
        return {
            "engine": "Asterisk PJSIP + AudioSocket -> JarvisCore",
            "number_configured": bool(os.environ.get("JARVIS_PHONE_NUMBER")),
            "number": os.environ.get("JARVIS_PHONE_NUMBER", "") or None,
            "allowlist_count": len(self.allowlist),
            "pin_required": bool(self.pin_hash),
            "outbound_enabled": self.outbound_enabled,
            "record_audio": self.record_audio,
            "transcript_enabled": self.transcribe_enabled,
            "stt_connected": self.transcribe is not None,
            "tts_connected": self.synthesize is not None,
            "minutes_today": round(self.minutes_today(), 2),
            "max_minutes_day": self.max_minutes_day,
            "cost_today_eur_est": self.cost_today_eur(),
            "budget_eur_day": self.budget_eur_day,
            "calls": [{"call_id": c.call_id, "caller": c.caller,
                       "authorized": c.authorized, "minutes": round(c.minutes, 2),
                       "barge_ins": c.barge_ins,
                       "transcript": c.transcript if self.transcribe_enabled else []}
                      for c in self.calls[-20:]],
            "honesty": ("Numero +39 reale richiede provider SIP a pagamento e documenti: "
                        "nessun acquisto automatico. Vedi docs/TELEFONIA.md."),
        }
