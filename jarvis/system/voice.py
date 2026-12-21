"""Voice Engine: pipeline reale con componenti opzionali dichiarati.

Wake word openWakeWord, STT Faster-Whisper IT, VAD a energia, barge-in, TTS CosyVoice 3
(campione autorizzato private/voices/jarvis.wav) con fallback dichiarato. Nessun download
automatico pesante: le dipendenze stanno negli extra e lo stato è sempre ispezionabile.
Il runtime desktop esistente (jarvis/desktop*.py, voice/) resta il percorso Windows completo.
"""
from __future__ import annotations
import importlib.util, math, struct
from pathlib import Path
from typing import Any, Iterable

def _installed(name: str) -> bool: return importlib.util.find_spec(name) is not None

def voice_capabilities(reference: str = "private/voices/jarvis.wav") -> dict[str, Any]:
    ref = Path(reference)
    return {
        "wake_word": {"engine": "openWakeWord", "phrase": "Jarvis / hey_jarvis",
                      "installed": _installed("openwakeword"),
                      "note": "Ascolto sempre attivo solo se abilitato, con indicatore e disattivazione."},
        "stt": {"engine": "Faster-Whisper", "language": "it", "installed": _installed("faster_whisper")},
        "tts": {"engine": "CosyVoice 3 (locale)", "installed": _installed("cosyvoice"),
                "reference_sample": str(ref), "reference_present": ref.is_file(),
                "fallback": "Kokoro im_nicola / voce dispositivo, sempre dichiarato in UI."},
        "audio_io": {"sounddevice": _installed("sounddevice"), "numpy": _installed("numpy")},
        "barge_in": True, "vad": "energia RMS con soglia e silenzio configurabili",
    }

class EnergyVAD:
    """VAD reale a energia: rileva parlato/silenzio su frame PCM16 mono."""
    def __init__(self, threshold_rms: float = 0.012, silence_seconds: float = 0.7, sample_rate: int = 16000):
        self.threshold = threshold_rms; self.silence_seconds = silence_seconds; self.sample_rate = sample_rate
        self._silence = 0.0; self.speaking = False
    @staticmethod
    def rms(frame: bytes) -> float:
        if len(frame) < 2: return 0.0
        samples = struct.unpack(f"<{len(frame)//2}h", frame[:len(frame)//2*2])
        return math.sqrt(sum(s*s for s in samples)/len(samples)) / 32768.0
    def feed(self, frame: bytes) -> dict:
        level = self.rms(frame); dur = (len(frame)//2) / self.sample_rate
        if level >= self.threshold:
            started = not self.speaking; self.speaking = True; self._silence = 0.0
            return {"speaking": True, "started": started, "ended": False, "rms": level}
        if self.speaking:
            self._silence += dur
            if self._silence >= self.silence_seconds:
                self.speaking = False; self._silence = 0.0
                return {"speaking": False, "started": False, "ended": True, "rms": level}
        return {"speaking": self.speaking, "started": False, "ended": False, "rms": level}

class BargeIn:
    """Interruzione mentre JARVIS parla: energia microfono sopra soglia per N frame."""
    def __init__(self, threshold_rms: float = 0.02, frames_needed: int = 3):
        self.threshold = threshold_rms; self.frames_needed = frames_needed; self._count = 0
    def feed(self, frame: bytes, jarvis_speaking: bool) -> bool:
        if not jarvis_speaking: self._count = 0; return False
        self._count = self._count + 1 if EnergyVAD.rms(frame) >= self.threshold else 0
        if self._count >= self.frames_needed: self._count = 0; return True
        return False

def transcribe_wav(path: str, model_size: str = "small", language: str = "it") -> dict:
    if not _installed("faster_whisper"):
        return {"ok": False, "error": "Faster-Whisper non installato: installare extra [voice] sul PC, signore."}
    from faster_whisper import WhisperModel  # type: ignore
    model = WhisperModel(model_size, device="auto", compute_type="int8")
    segments, info = model.transcribe(path, language=language, vad_filter=True)
    text = "".join(s.text for s in segments).strip()
    return {"ok": True, "text": text, "language": info.language, "duration": info.duration}
