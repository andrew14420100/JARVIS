#!/usr/bin/env python3
"""Confronto reale voci italiane JARVIS: stesse frasi, motori installabili.

Uso (venv con piper-tts, kokoro-onnx, edge-tts, faster-whisper):
    taskset -c 0,1 python scripts/benchmark_voci.py \
        --modelli ~/workspace/jarvis-desktop/voci-confronto/modelli \
        --out ~/workspace/jarvis-desktop/voci-confronto

Misura per motore: tempo di caricamento, sintesi per frase (RTF), primo
audio (prima clausola, mediana/p95 su 5 prove), RSS di picco del processo,
durata/RMS/peak, e WER trascrivendo i campioni con faster-whisper base int8.
Tutti i motori ricevono il testo già normalizzato dalla pipeline italiana
(``normalize_for_speech_it``), come in produzione. Nessun clone vocale:
solo voci preset/originali dei modelli.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import resource
import struct
import sys
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.voice.italian import (StageLatencies, apply_volume_pcm16,  # noqa: E402
                                  normalize_for_speech_it,
                                  split_for_streaming)


def word_error_rate(reference: str, hypothesis: str) -> float:
    """WER Levenshtein su parole (stessa logica di jarvis.system.voice,
    duplicata per non importare il Core nel venv di benchmark)."""
    import re
    import unicodedata

    def words(text: str) -> list[str]:
        s = unicodedata.normalize("NFKD", (text or "").lower())
        s = "".join(c for c in s if not unicodedata.combining(c))
        return re.sub(r"[^a-z0-9 ]", " ", s).split()

    ref, hyp = words(reference), words(hypothesis)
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

FRASI = {
    "01-saluto": "Buonasera, signore. I sistemi sono operativi e la rete è stabile.",
    "02-numeri-date": "Sono le 21:45 del 22/12/2026. Il piano costa 4,99 € "
                      "al mese, con uno sconto del 20% fino al 1 gennaio.",
    "03-ironia": "Naturalmente, signore. Ho già corretto l'errore, con la "
                 "consueta discrezione.",
    "04-lunga": "Ho controllato i server, la memoria e gli agenti: tutto "
                "risponde, signore, anche se uno dei servizi ha avuto "
                "bisogno di un piccolo incoraggiamento.",
    "05-domanda-nomi": "Desidera che apra WhatsApp sul suo iPhone, signore, "
                       "oppure preferisce prima il riepilogo della giornata?",
    "06-jarvis": "Sono Jarvis, signore, al suo servizio. Mi dica pure, "
                 "senza ripetere il mio nome a ogni frase.",
}


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def write_wav(path: Path, pcm: bytes, sample_rate: int) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)


def float_to_pcm16(samples) -> bytes:
    return struct.pack(f"<{len(samples)}h",
                       *[max(-32768, min(32767, int(s * 32767)))
                         for s in samples])


def audio_stats(pcm: bytes, sample_rate: int) -> dict:
    n = len(pcm) // 2
    samples = struct.unpack(f"<{n}h", pcm[:n * 2]) if n else ()
    rms = math.sqrt(sum(s * s for s in samples) / n) / 32768 if n else 0.0
    peak = max((abs(s) for s in samples), default=0) / 32768
    return {"durata_s": round(n / sample_rate, 2), "rms": round(rms, 3),
            "peak": round(peak, 3)}


class PiperEngine:
    def __init__(self, model: Path, length_scale: float = 1.04):
        from piper import PiperVoice
        from piper.config import SynthesisConfig
        self.voice = PiperVoice.load(str(model))
        self.config = SynthesisConfig(length_scale=length_scale)
        self.sample_rate = int(self.voice.config.sample_rate)

    def synth(self, text: str) -> bytes:
        pcm = b"".join(c.audio_int16_bytes
                       for c in self.voice.synthesize(text, self.config))
        return apply_volume_pcm16(pcm, sample_rate=self.sample_rate)


class KokoroEngine:
    def __init__(self, modelli: Path, voice: str, speed: float = 0.98,
                 model_file: str = "kokoro-v1.0.onnx"):
        from kokoro_onnx import Kokoro
        self.kokoro = Kokoro(str(modelli / model_file),
                             str(modelli / "voices-v1.0.bin"))
        self.voice, self.speed, self.sample_rate = voice, speed, 24000

    def synth(self, text: str) -> bytes:
        samples, rate = self.kokoro.create(text, voice=self.voice,
                                           speed=self.speed, lang="it")
        self.sample_rate = int(rate)
        return apply_volume_pcm16(float_to_pcm16(samples),
                                  sample_rate=self.sample_rate)


class EdgeEngine:
    """Cloud senza chiave (endpoint non ufficiale: solo confronto)."""
    sample_rate = 24000

    def synth(self, text: str) -> bytes:
        import edge_tts

        async def run() -> bytes:
            comm = edge_tts.Communicate(
                text, "it-IT-GiuseppeMultilingualNeural",
                rate="-8%", pitch="-6Hz")
            out = b""
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    out += chunk["data"]
            return out

        mp3 = asyncio.run(run())
        # MP3 -> PCM16 24 kHz con ffmpeg (presente sul server)
        import subprocess
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "s16le",
             "-ac", "1", "-ar", str(self.sample_rate), "pipe:1"],
            input=mp3, capture_output=True, check=True)
        return apply_volume_pcm16(proc.stdout, sample_rate=self.sample_rate)


def benchmark_engine(name: str, factory, out_dir: Path) -> dict:
    print(f"[{name}] caricamento…", flush=True)
    rss_before = rss_mb()
    t0 = time.perf_counter()
    engine = factory()
    load_s = time.perf_counter() - t0
    result: dict = {"motore": name, "caricamento_s": round(load_s, 2),
                    "rss_picco_mb": round(rss_mb()),
                    "rss_delta_mb": round(rss_mb() - rss_before),
                    "frasi": {}}
    lat = StageLatencies()
    first_clause = split_for_streaming(
        normalize_for_speech_it(FRASI["04-lunga"]))[0].text
    for _ in range(5):  # primo audio: prima clausola, a caldo
        t0 = time.perf_counter()
        engine.synth(first_clause)
        lat.record("primo_audio", (time.perf_counter() - t0) * 1000)
    result["primo_audio_ms"] = lat.summary()["primo_audio"]
    engine_dir = out_dir / name
    engine_dir.mkdir(parents=True, exist_ok=True)
    for key, frase in FRASI.items():
        normalized = normalize_for_speech_it(frase)
        t0 = time.perf_counter()
        pcm = engine.synth(normalized)
        synth_s = time.perf_counter() - t0
        stats = audio_stats(pcm, engine.sample_rate)
        write_wav(engine_dir / f"{key}.wav", pcm, engine.sample_rate)
        result["frasi"][key] = {
            "testo": frase, "normalizzato": normalized,
            "sintesi_s": round(synth_s, 3),
            "rtf": round(synth_s / stats["durata_s"], 3) if stats["durata_s"] else None,
            **stats}
        print(f"[{name}] {key}: sintesi {synth_s:.2f}s "
              f"audio {stats['durata_s']}s RTF {result['frasi'][key]['rtf']}",
              flush=True)
    result["rss_picco_mb"] = round(rss_mb())
    return result


def transcribe_wer(results: dict, out_dir: Path) -> dict:
    """WER reale: faster-whisper base int8 italiano sui campioni generati."""
    from faster_whisper import WhisperModel
    t0 = time.perf_counter()
    model = WhisperModel("base", device="cpu", compute_type="int8",
                         cpu_threads=2)
    load_s = time.perf_counter() - t0
    lat = StageLatencies()
    import numpy as np

    def load_16k(path: Path):
        # Array diretto: il decode via PyAV è fragile tra versioni.
        with wave.open(str(path), "rb") as wf:
            rate, raw = wf.getframerate(), wf.readframes(wf.getnframes())
        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
        if rate != 16000:
            n = int(len(audio) * 16000 / rate)
            audio = np.interp(np.linspace(0, len(audio) - 1, n),
                              np.arange(len(audio)), audio).astype(np.float32)
        return audio

    for name, data in results.items():
        for key, frase in FRASI.items():
            path = out_dir / name / f"{key}.wav"
            t0 = time.perf_counter()
            segments, _ = model.transcribe(load_16k(path), language="it",
                                           beam_size=1, vad_filter=False)
            text = " ".join(s.text.strip() for s in segments).strip()
            lat.record("trascrizione", (time.perf_counter() - t0) * 1000)
            reference = normalize_for_speech_it(frase)
            for spoken, written in (("Giarvis", "Jarvis"),
                                    ("Uotsapp", "WhatsApp"),
                                    ("Aifon", "iPhone")):
                reference = reference.replace(spoken, written)
            # Whisper scrive le cifre ("21 e 45"): normalizza anche
            # l'ipotesi, altrimenti il WER misura la grafia, non l'audio.
            hypothesis = normalize_for_speech_it(text)
            for spoken, written in (("Giarvis", "Jarvis"),
                                    ("Uotsapp", "WhatsApp"),
                                    ("Aifon", "iPhone")):
                hypothesis = hypothesis.replace(spoken, written)
            data["frasi"][key]["trascrizione"] = text
            data["frasi"][key]["wer"] = round(
                word_error_rate(reference, hypothesis), 3)
        wers = [f["wer"] for f in data["frasi"].values()]
        data["wer_medio"] = round(sum(wers) / len(wers), 3)
        print(f"[WER] {name}: medio {data['wer_medio']}", flush=True)
    return {"modello": "faster-whisper base int8 (2 thread)",
            "caricamento_s": round(load_s, 2),
            "trascrizione_ms": lat.summary()["trascrizione"],
            "rss_picco_mb": round(rss_mb())}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--modelli", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--skip-edge", action="store_true")
    args = parser.parse_args()
    modelli, out_dir = Path(args.modelli), Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    os.environ.setdefault("ONNX_THREADS", "2")

    engines = {
        "piper-riccardo-x_low": lambda: PiperEngine(
            modelli / "it_IT-riccardo-x_low.onnx"),
        "piper-giorgio": lambda: PiperEngine(modelli / "it_IT-giorgio.onnx"),
        "piper-paola-medium": lambda: PiperEngine(
            modelli / "it_IT-paola-medium.onnx"),
        "piper-serena-medium": lambda: PiperEngine(
            modelli / "it_IT-serena-medium.onnx"),
        "kokoro-im_nicola": lambda: KokoroEngine(modelli, "im_nicola"),
        "kokoro-im_nicola-int8": lambda: KokoroEngine(
            modelli, "im_nicola", model_file="kokoro-v1.0.int8.onnx"),
        "kokoro-if_sara": lambda: KokoroEngine(modelli, "if_sara"),
    }
    if not args.skip_edge:
        engines["edge-giuseppe-cloud"] = EdgeEngine

    results: dict = {}
    for name, factory in engines.items():
        try:
            results[name] = benchmark_engine(name, factory, out_dir)
        except Exception as exc:  # blocco dichiarato, mai campione finto
            results[name] = {"motore": name, "errore": f"{type(exc).__name__}: {exc}"}
            print(f"[{name}] ERRORE {exc}", flush=True)
    ok = {k: v for k, v in results.items() if "frasi" in v}
    stt = transcribe_wer(ok, out_dir) if ok else {}
    payload = {"frasi": FRASI, "motori": results, "stt_wer": stt,
               "nota_cpu": "processo limitato a 2 CPU (taskset) per simulare "
                           "AWS 2 vCPU; CPU host diversa da AWS, valori "
                           "indicativi non garantiti"}
    (out_dir / "risultati.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", out_dir / "risultati.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
