"""Voice Engine: pipeline reale con componenti opzionali dichiarati.

Componenti (tutti lazy: nessun import pesante né download automatico):
- Wake word: openWakeWord sul PC (extra [voice]); nel browser la UI usa il
  riconoscimento continuo Web Speech con parola «Jarvis» + pulsante fallback.
- STT: Faster-Whisper italiano (``FasterWhisperSTT``), modello in cache.
- TTS: Piper locale (``PiperTTS``, binario ``piper`` o pacchetto ``piper-tts``,
  modello da ``JARVIS_PIPER_MODEL``) con fallback dichiarato: se Piper manca,
  ``synthesize`` restituisce ``None`` e lo stato lo dice — nessuna voce finta.
  CosyVoice 3 resta il percorso desktop Windows (jarvis/voice/).
- VAD a energia con isteresi, barge-in, resampling PCM16 puro Python,
  generazione WAV sintetico per collaudi locali senza microfono.

Lo stato è sempre ispezionabile via ``voice_capabilities()`` / ``status()``.
"""
from __future__ import annotations

import importlib.util
import io
import math
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from ..voice.italian import (StageLatencies, apply_volume_pcm16,
                             normalize_for_speech_it, silence_pcm16,
                             split_for_streaming)


def _installed(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


# --------------------------------------------------------------------------
# PCM16 helpers (puro Python: niente numpy obbligatorio, budget RAM basso)
# --------------------------------------------------------------------------

def pcm16_samples(pcm: bytes) -> tuple[int, ...]:
    n = len(pcm) // 2
    return struct.unpack(f"<{n}h", pcm[: n * 2]) if n else ()


def samples_to_pcm16(samples: Iterable[float]) -> bytes:
    out = [max(-32768, min(32767, int(round(s)))) for s in samples]
    return struct.pack(f"<{len(out)}h", *out) if out else b""


def resample_pcm16(pcm: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Resampling lineare PCM16 mono (8 kHz telefonia <-> 16/22.05 kHz STT/TTS)."""
    if src_rate == dst_rate or not pcm:
        return pcm
    src = pcm16_samples(pcm)
    if not src:
        return b""
    n_out = max(1, int(len(src) * dst_rate / src_rate))
    ratio = src_rate / dst_rate
    out = []
    for i in range(n_out):
        pos = i * ratio
        lo = int(pos)
        hi = min(lo + 1, len(src) - 1)
        frac = pos - lo
        out.append(src[lo] * (1 - frac) + src[hi] * frac)
    return samples_to_pcm16(out)


def pcm16_to_wav(pcm: bytes, sample_rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def wav_to_pcm16(data: bytes) -> tuple[bytes, int]:
    """Legge WAV mono/stereo 16-bit -> (pcm mono, sample_rate)."""
    with wave.open(io.BytesIO(data), "rb") as wf:
        rate, channels, width = wf.getframerate(), wf.getnchannels(), wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if width != 2:
        raise ValueError(f"WAV a {width * 8} bit non supportato (serve PCM16).")
    if channels > 1:
        s = pcm16_samples(raw)
        raw = samples_to_pcm16(
            sum(s[i:i + channels]) / channels for i in range(0, len(s) - channels + 1, channels))
    return raw, rate


def synthetic_speech_wav(seconds: float = 1.2, sample_rate: int = 8000,
                         base_hz: float = 140.0) -> bytes:
    """Audio sintetico tipo voce (armoniche + inviluppo sillabico) per collaudi.

    Non è parlato intelligibile: serve a esercitare VAD/turni/pipeline
    AudioSocket in locale senza microfono né registrazioni reali.
    """
    frames = []
    total = int(seconds * sample_rate)
    for i in range(total):
        t = i / sample_rate
        syllable = 0.55 + 0.45 * math.sin(2 * math.pi * 3.7 * t) ** 2
        f0 = base_hz * (1 + 0.12 * math.sin(2 * math.pi * 0.9 * t))
        v = (math.sin(2 * math.pi * f0 * t)
             + 0.5 * math.sin(2 * math.pi * 2 * f0 * t + 0.4)
             + 0.25 * math.sin(2 * math.pi * 3 * f0 * t + 0.9))
        frames.append(9000 * syllable * v / 1.75)
    return pcm16_to_wav(samples_to_pcm16(frames), sample_rate)


def silence_pcm(seconds: float, sample_rate: int = 8000) -> bytes:
    return b"\x00\x00" * int(seconds * sample_rate)


def split_sentences(text: str) -> list[str]:
    """Frasi per sintesi progressiva: JARVIS inizia a parlare alla prima frase."""
    parts = re.split(r"(?<=[.!?…])\s+|(?<=[;:])\s+(?=[A-ZÀ-Þ])", (text or "").strip())
    out: list[str] = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        while len(part) > 240:  # frasi lunghe: taglio a virgola/spazio
            cut = part.rfind(", ", 0, 240)
            if cut < 80:
                cut = part.rfind(" ", 0, 240)
            if cut < 40:
                break
            out.append(part[:cut + 1].strip())
            part = part[cut + 1:].strip()
        if part:
            out.append(part)
    return out


# --------------------------------------------------------------------------
# VAD / barge-in
# --------------------------------------------------------------------------

class EnergyVAD:
    """VAD reale a energia: parlato/silenzio su frame PCM16 mono, con isteresi.

    ``feed`` ritorna started/ended: l'endpointing dei turni (telefonia e voce)
    si basa su ``ended`` dopo ``silence_seconds`` di silenzio, non su finestre
    fisse. La soglia si adatta al rumore di fondo stimato nei frame quieti.
    """

    def __init__(self, threshold_rms: float = 0.012, silence_seconds: float = 0.7,
                 sample_rate: int = 16000, adaptive: bool = True):
        self.threshold = threshold_rms
        self.silence_seconds = silence_seconds
        self.sample_rate = sample_rate
        self.adaptive = adaptive
        self.noise_floor = threshold_rms / 3
        self._silence = 0.0
        self.speaking = False
        self.speech_seconds = 0.0

    @staticmethod
    def rms(frame: bytes) -> float:
        samples = pcm16_samples(frame)
        if not samples:
            return 0.0
        return math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768.0

    @property
    def effective_threshold(self) -> float:
        if not self.adaptive:
            return self.threshold
        return max(self.threshold, self.noise_floor * 3.0)

    def feed(self, frame: bytes) -> dict:
        level = self.rms(frame)
        dur = (len(frame) // 2) / self.sample_rate
        if level >= self.effective_threshold:
            started = not self.speaking
            self.speaking = True
            self._silence = 0.0
            self.speech_seconds += dur
            return {"speaking": True, "started": started, "ended": False, "rms": level}
        if self.adaptive and not self.speaking:
            self.noise_floor = 0.95 * self.noise_floor + 0.05 * level
        if self.speaking:
            self._silence += dur
            if self._silence >= self.silence_seconds:
                self.speaking = False
                self._silence = 0.0
                spoken, self.speech_seconds = self.speech_seconds, 0.0
                return {"speaking": False, "started": False, "ended": True,
                        "rms": level, "speech_seconds": spoken}
        return {"speaking": self.speaking, "started": False, "ended": False, "rms": level}

    def reset(self) -> None:
        self.speaking = False
        self._silence = 0.0
        self.speech_seconds = 0.0


class BargeIn:
    """Interruzione mentre JARVIS parla: energia sopra soglia per N frame."""

    def __init__(self, threshold_rms: float = 0.02, frames_needed: int = 3):
        self.threshold = threshold_rms
        self.frames_needed = frames_needed
        self._count = 0

    def feed(self, frame: bytes, jarvis_speaking: bool) -> bool:
        if not jarvis_speaking:
            self._count = 0
            return False
        self._count = self._count + 1 if EnergyVAD.rms(frame) >= self.threshold else 0
        if self._count >= self.frames_needed:
            self._count = 0
            return True
        return False


# --------------------------------------------------------------------------
# STT: Faster-Whisper (lazy, modello in cache, int8 per budget RAM)
# --------------------------------------------------------------------------

class FasterWhisperSTT:
    """STT italiano reale se faster-whisper è installato; altrimenti dichiarato."""

    name = "faster-whisper"

    def __init__(self, model_size: str | None = None, language: str = "it"):
        self.model_size = model_size or os.environ.get("JARVIS_STT_MODEL", "small")
        self.language = language
        self._model = None
        self._lock = threading.Lock()
        self.last_error: str | None = None
        self.last_latency_ms: float | None = None

    @property
    def available(self) -> bool:
        return _installed("faster_whisper")

    def status(self) -> dict:
        return {"engine": self.name, "model": self.model_size, "language": self.language,
                "installed": self.available, "loaded": self._model is not None,
                "last_latency_ms": self.last_latency_ms, "last_error": self.last_error,
                "fallback": None if self.available else
                "STT non installato: extra [voice] sul server/PC; nel browser usa Web Speech IT."}

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel  # type: ignore
            self._model = WhisperModel(
                self.model_size, device=os.environ.get("JARVIS_STT_DEVICE", "cpu"),
                compute_type=os.environ.get("JARVIS_STT_COMPUTE", "int8"))
        return self._model

    def transcribe_pcm16(self, pcm: bytes, sample_rate: int = 8000) -> Optional[str]:
        """PCM16 mono -> testo IT, o None dichiarato se motore assente/errore."""
        if not self.available or not pcm:
            return None
        t0 = time.time()
        try:
            with self._lock:
                model = self._load()
                pcm16k = resample_pcm16(pcm, sample_rate, 16000)
                source: Any = io.BytesIO(pcm16_to_wav(pcm16k, 16000))
                try:
                    # Array float32 diretto: evita decode_audio/PyAV (fragile
                    # tra versioni) e il giro WAV; fallback BytesIO dichiarato.
                    import numpy as np  # type: ignore
                    source = (np.frombuffer(pcm16k, dtype=np.int16)
                              .astype(np.float32) / 32768.0)
                except Exception:
                    pass
                segments, _info = model.transcribe(
                    source, language=self.language, vad_filter=True,
                    beam_size=1)
                text = "".join(s.text for s in segments).strip()
            self.last_latency_ms = round((time.time() - t0) * 1000)
            self.last_error = None
            return text
        except Exception as exc:  # mai fingere una trascrizione
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None

    __call__ = transcribe_pcm16


def transcribe_wav(path: str, model_size: str = "small", language: str = "it") -> dict:
    stt = FasterWhisperSTT(model_size, language)
    if not stt.available:
        return {"ok": False,
                "error": "Faster-Whisper non installato: installare extra [voice], signore."}
    pcm, rate = wav_to_pcm16(Path(path).read_bytes())
    text = stt.transcribe_pcm16(pcm, rate)
    if text is None:
        return {"ok": False, "error": stt.last_error or "Trascrizione fallita."}
    return {"ok": True, "text": text, "language": language,
            "duration": len(pcm) / 2 / rate, "latency_ms": stt.last_latency_ms}


# --------------------------------------------------------------------------
# TTS: Piper locale (binario o pacchetto), fallback dichiarato
# --------------------------------------------------------------------------

class PiperTTS:
    """Sintesi IT locale con Piper. Modello ONNX da JARVIS_PIPER_MODEL.

    Ritorna PCM16 mono al sample-rate del modello (tipico 22050 Hz) o
    ``None`` se Piper/modello mancano: il chiamante dichiara il fallback
    (voce dispositivo nel browser; in telefonia nessuna finzione).
    """

    name = "piper"

    def __init__(self, model_path: str | None = None):
        self.model_path = model_path or os.environ.get("JARVIS_PIPER_MODEL", "")
        self.binary = shutil.which(os.environ.get("JARVIS_PIPER_BIN", "piper"))
        self._voice = None
        self._lock = threading.Lock()
        self.last_error: str | None = None
        self.last_latency_ms: float | None = None
        self.sample_rate = 22050

    @property
    def available(self) -> bool:
        return bool(self.model_path and Path(self.model_path).is_file()
                    and (self.binary or _installed("piper")))

    def status(self) -> dict:
        return {"engine": self.name, "installed": bool(self.binary or _installed("piper")),
                "binary": self.binary, "model": self.model_path or None,
                "model_present": bool(self.model_path and Path(self.model_path).is_file()),
                "available": self.available, "sample_rate": self.sample_rate,
                "last_latency_ms": self.last_latency_ms, "last_error": self.last_error,
                "fallback": None if self.available else
                "Piper/modello IT assente: voce dispositivo nel browser; telefonia muta dichiarata."}

    def synthesize_pcm16(self, text: str) -> Optional[bytes]:
        # Normalizzazione italiana sempre: date/numeri/valute in parole,
        # altrimenti Piper li legge male o li salta (docs/VOCE-ITALIANA.md).
        text = normalize_for_speech_it(text or "")
        if not text or not self.available:
            return None
        t0 = time.time()
        try:
            with self._lock:
                pcm = self._via_package(text) if _installed("piper") else self._via_binary(text)
            self.last_latency_ms = round((time.time() - t0) * 1000)
            self.last_error = None
            return apply_volume_pcm16(pcm, sample_rate=self.sample_rate)
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None

    def _via_package(self, text: str) -> bytes:
        if self._voice is None:
            from piper import PiperVoice  # type: ignore
            self._voice = PiperVoice.load(self.model_path)
            self.sample_rate = int(getattr(self._voice.config, "sample_rate", 22050))
        chunks = []
        for chunk in self._voice.synthesize(text):  # piper-tts >= 1.3
            chunks.append(chunk.audio_int16_bytes)
        return b"".join(chunks)

    def _via_binary(self, text: str) -> bytes:
        proc = subprocess.run(
            [self.binary, "--model", self.model_path, "--output-raw"],
            input=text.encode(), capture_output=True, timeout=60, check=True)
        return proc.stdout

    def synthesize_8k(self, text: str) -> Optional[bytes]:
        """PCM16 8 kHz pronto per AudioSocket (slin16 telefonico)."""
        pcm = self.synthesize_pcm16(text)
        return None if pcm is None else resample_pcm16(pcm, self.sample_rate, 8000)

    __call__ = synthesize_8k


class DeclaredFallbackTTS:
    """Interfaccia TTS quando nessun motore è disponibile: silenzio dichiarato.

    Non inventa voce: ``synthesize_8k`` ritorna None e ``status`` spiega cosa
    manca. Usata dai test e come default onesto in telefonia.
    """

    name = "fallback-dichiarato"
    available = False
    sample_rate = 8000

    def status(self) -> dict:
        return {"engine": self.name, "available": False,
                "fallback": "Nessun TTS locale: installare Piper + modello IT "
                            "(JARVIS_PIPER_MODEL) o usare la voce del browser."}

    def synthesize_pcm16(self, text: str) -> None:
        return None

    def synthesize_8k(self, text: str) -> None:
        return None

    __call__ = synthesize_8k


# --------------------------------------------------------------------------
# Misure e robustezza microfono (ciclo 3)
# --------------------------------------------------------------------------

def normalize_text_it(text: str) -> list[str]:
    """Normalizzazione IT per WER: minuscole, accenti e punteggiatura via."""
    import unicodedata
    s = unicodedata.normalize("NFKD", (text or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]", " ", s).split()


def word_error_rate(reference: str, hypothesis: str) -> float:
    """WER reale (Levenshtein su parole normalizzate); 0 = trascrizione esatta."""
    ref, hyp = normalize_text_it(reference), normalize_text_it(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    row = list(range(len(hyp) + 1))
    for i, rw in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, hw in enumerate(hyp, 1):
            cur = row[j]
            row[j] = min(row[j] + 1, row[j - 1] + 1, prev + (rw != hw))
            prev = cur
    return row[len(hyp)] / len(ref)


def normalize_gain_pcm16(pcm: bytes, target_rms: float = 0.12,
                         max_gain: float = 12.0) -> bytes:
    """Alza il livello di un microfono ovattato/debole (es. Sound Blaster
    con soppressione aggressiva) prima di VAD/STT, senza saturare: guadagno
    limitato e picco clampato a 0.98. Silenzio resta silenzio."""
    samples = pcm16_samples(pcm)
    if not samples:
        return pcm
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768.0
    if rms < 1e-4:
        return pcm
    gain = min(max_gain, target_rms / rms)
    if gain <= 1.05:
        return pcm
    peak = max(abs(s) for s in samples) / 32768.0
    if peak * gain > 0.98:
        gain = 0.98 / peak
    return samples_to_pcm16(s * gain for s in samples)


class LatencyTracker:
    """Latenze voce misurate (ms): ultimo, media, campioni. Nessun numero
    inventato: finché non c'è una misura, i campi restano None.

    ``summary()`` aggiunge mediana/p95; per gli stadi separati
    (wake/trascrizione/primo audio/interruzione) vedi ``StageLatencies``.
    """

    def __init__(self) -> None:
        self.samples = 0
        self.last_ms: float | None = None
        self._avg: float | None = None
        self._values: list[float] = []

    def record(self, ms: float) -> dict:
        self.samples += 1
        self.last_ms = round(ms)
        self._avg = ms if self._avg is None else \
            self._avg + (ms - self._avg) / self.samples
        self._values.append(float(ms))
        del self._values[:-200]
        return self.status()

    def status(self) -> dict:
        return {"samples": self.samples, "last_ms": self.last_ms,
                "avg_ms": None if self._avg is None else round(self._avg)}

    def summary(self) -> dict:
        stage = StageLatencies()
        for value in self._values:
            stage.record("sintesi_frase", value)
        return {**self.status(),
                **{k: v for k, v in stage.summary()["sintesi_frase"].items()
                   if k in ("median_ms", "p95_ms")}}


# Latenze per stadio condivise dal processo (wake/STT/primo audio/stop).
stage_latencies = StageLatencies()


def synthesize_stream(tts: Any, text: str):
    """TTS progressivo per frasi: yield (frase, pcm16|None, latenza_ms).

    JARVIS inizia a parlare alla prima frase mentre le altre si sintetizzano;
    tra una frase e l'altra viene inserita la pausa prosodica esplicita
    (punto > punto e virgola > virgola). Se il motore è il fallback
    dichiarato, pcm è None e il chiamante lo dice.
    """
    sample_rate = int(getattr(tts, "sample_rate", 22050) or 22050)
    for chunk in split_for_streaming(normalize_for_speech_it(text or "")):
        t0 = time.time()
        pcm = tts.synthesize_pcm16(chunk.text)
        latency = round((time.time() - t0) * 1000)
        stage_latencies.record("sintesi_frase", latency)
        if pcm and chunk.pause_after_ms:
            pcm = pcm + silence_pcm16(chunk.pause_after_ms, sample_rate)
        yield chunk.text, pcm, latency


def default_stt() -> FasterWhisperSTT:
    return FasterWhisperSTT()


def default_tts() -> PiperTTS | DeclaredFallbackTTS:
    piper = PiperTTS()
    return piper if piper.available else DeclaredFallbackTTS()


def voice_capabilities(reference: str = "private/voices/jarvis.wav") -> dict[str, Any]:
    ref = Path(reference)
    stt, tts = FasterWhisperSTT(), PiperTTS()
    return {
        "wake_word": {"engine": "openWakeWord (PC) / Web Speech continuo (browser)",
                      "phrase": "Jarvis",
                      "installed": _installed("openwakeword"),
                      "note": "Ascolto sempre attivo solo se abilitato in UI, con "
                              "indicatore visibile e disattivazione immediata."},
        "stt": stt.status(),
        "tts": {**tts.status(), "http": tts.available, "endpoint": "/api/system/voice/tts" if tts.available else None,
                "desktop_engine": "CosyVoice 3 (locale, percorso Windows)",
                "reference_sample": str(ref), "reference_present": ref.is_file()},
        "audio_io": {"sounddevice": _installed("sounddevice"), "numpy": _installed("numpy")},
        "barge_in": True,
        "italian_pipeline": {
            "normalizzazione": "date/ore/numeri/valute/percentuali/ordinali/"
                               "abbreviazioni/pronunce in parole italiane",
            "streaming": "frasi con pause prosodiche esplicite, prima "
                         "clausola corta per il primo audio",
            "volume": "RMS costante con limiter e fade anti-click",
            "sessione": "wake una volta, follow-up senza ripetere "
                        "(WakeSession, default 12 s)",
            "endpoint": "silenzio 0,42 s, 0,95 s se frase sospesa",
            "eco": "correlazione col riferimento TTS + ducking -12 dB "
                   "durante la verifica barge-in",
            "latenze_ms": stage_latencies.summary(),
        },
        "vad": "energia RMS adattiva con isteresi e silenzio configurabile",
        "browser": {"echo_cancellation": True, "noise_suppression": True,
                    "interim_transcript": True, "progressive_tts": "per frasi IT"},
    }
