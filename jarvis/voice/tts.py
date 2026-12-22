from __future__ import annotations

import threading
from typing import Any

from .italian import normalize_for_speech_it, split_for_streaming


class LocalTTS:
    """Lazy local Kokoro TTS wrapper (voce italiana maschile di serie).

    The engine is optional and only loaded on a local desktop machine. This
    keeps the Emergent preview/backend independent from Torch/Kokoro.
    Default: ``im_nicola`` (maschile italiano, Apache-2.0) a velocità calma;
    prima era ``af_heart``/inglese, sbagliato per JARVIS italiano.
    """

    def __init__(
        self,
        voice: str = "im_nicola",
        speed: float = 0.98,
        lang_code: str = "i",
        sample_rate: int = 24000,
    ) -> None:
        self.voice = voice
        self.speed = speed
        self.lang_code = lang_code
        self.sample_rate = sample_rate
        self._pipeline: Any | None = None
        self._speaking = threading.Event()
        self._interrupt = threading.Event()

    @staticmethod
    def dependency_status() -> dict[str, bool]:
        status: dict[str, bool] = {}
        for module in ("kokoro", "sounddevice", "numpy"):
            try:
                __import__(module)
                status[module] = True
            except Exception:
                status[module] = False
        return status

    def available(self) -> bool:
        return all(self.dependency_status().values())

    def _get_pipeline(self):
        if self._pipeline is None:
            from kokoro import KPipeline

            self._pipeline = KPipeline(lang_code=self.lang_code)
        return self._pipeline

    def is_speaking(self) -> bool:
        return self._speaking.is_set()

    def stop(self) -> None:
        self._interrupt.set()
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:
            pass
        self._speaking.clear()

    @staticmethod
    def _sentences(text: str) -> list[str]:
        return [c.text for c in split_for_streaming(
            normalize_for_speech_it(text))]

    def _synthesize(self, text: str):
        import numpy as np

        pipeline = self._get_pipeline()
        chunks = []
        for _graphemes, _phonemes, audio in pipeline(text, voice=self.voice, speed=self.speed):
            if self._interrupt.is_set():
                break
            if audio is not None:
                chunks.append(audio)
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(chunks).astype(np.float32, copy=False)

    def speak(self, text: str, streamed: bool = True) -> None:
        if not text or not text.strip():
            return

        import sounddevice as sd

        import numpy as np

        self._interrupt.clear()
        chunks = (split_for_streaming(normalize_for_speech_it(text))
                  if streamed else
                  split_for_streaming(normalize_for_speech_it(text),
                                      max_chars=10_000,
                                      first_chunk_max=10_000))
        self._speaking.set()
        try:
            for chunk in chunks:
                if self._interrupt.is_set():
                    break
                audio = self._synthesize(chunk.text)
                if audio.size == 0 or self._interrupt.is_set():
                    continue
                # Volume costante + limiter: Kokoro esce più basso di Edge.
                peak = float(np.max(np.abs(audio))) or 1.0
                rms = float(np.sqrt(np.mean(audio * audio))) or peak
                gain = min(4.0, 0.16 / rms, 0.92 / peak)
                audio = (audio * gain).astype(np.float32, copy=False)
                if chunk.pause_after_ms:
                    audio = np.concatenate([
                        audio,
                        np.zeros(int(self.sample_rate
                                     * chunk.pause_after_ms / 1000),
                                 dtype=np.float32)])
                sd.play(audio, samplerate=self.sample_rate)
                while True:
                    stream = sd.get_stream()
                    if not stream or not stream.active:
                        break
                    if self._interrupt.wait(0.05):
                        sd.stop()
                        break
        finally:
            try:
                sd.stop()
            except Exception:
                pass
            self._speaking.clear()
            self._interrupt.clear()
