"""Adattatore OPZIONALE LM Studio, disattivato di default. Mai dipendenza né percorso principale.
JARVIS usa il proprio motore llama.cpp (inference.py) e i propri modelli (models.py)."""
from __future__ import annotations
import os, platform, shutil, socket
from pathlib import Path
from typing import Any
import httpx
from .net import http_client
import psutil

CANDIDATE_PORTS = (1234, 1235, 8080, 8000)
MODEL_EXTS = (".gguf", ".safetensors", ".bin")

def _probe(base: str, timeout: float = 2.0) -> dict[str, Any]:
    try:
        with http_client(timeout=timeout) as c:
            r = c.get(f"{base}/v1/models"); r.raise_for_status()
            data = r.json().get("data", [])
            return {"reachable": True, "base_url": f"{base}/v1",
                    "models_exposed": [m.get("id") for m in data if m.get("id")]}
    except Exception as exc:
        return {"reachable": False, "base_url": f"{base}/v1", "error": str(exc)[:200]}

def lmstudio_process() -> dict[str, Any]:
    for p in psutil.process_iter(["pid","name","exe"]):
        try:
            name = (p.info.get("name") or "").lower()
            if "lm studio" in name or "lmstudio" in name:
                return {"running": True, "pid": p.info["pid"], "name": p.info["name"], "exe": p.info.get("exe")}
        except Exception: continue
    return {"running": False}

def model_folders() -> list[dict[str, Any]]:
    home = Path.home(); candidates = [
        home/".cache"/"lm-studio"/"models", home/".lmstudio"/"models",
        home/"AppData"/"Local"/"LM Studio"/"models", home/"Documents"/"LM Studio"/"models",
    ]
    env = os.environ.get("LM_STUDIO_MODELS_DIR")
    if env: candidates.insert(0, Path(env))
    out = []
    for folder in candidates:
        if folder.is_dir():
            files = [str(p) for p in folder.rglob("*") if p.suffix.lower() in MODEL_EXTS]
            out.append({"path": str(folder), "model_files": len(files), "sample": files[:20]})
    return out

def discover_lmstudio(configured: str = "http://127.0.0.1:1234/v1") -> dict[str, Any]:
    bases = []
    cfg = configured.rstrip("/").removesuffix("/v1")
    if cfg: bases.append(cfg)
    for port in CANDIDATE_PORTS:
        b = f"http://127.0.0.1:{port}"
        if b not in bases: bases.append(b)
    probes = [_probe(b) for b in bases]
    found = next((p for p in probes if p["reachable"]), None)
    proc = lmstudio_process(); folders = model_folders()
    exe = shutil.which("lms") or shutil.which("LM Studio")
    guide = []
    if not found:
        guide = ["Apra LM Studio sul PC, signore.",
                 "Carichi un modello (consigliati Qwen o Ministral compatibili con 16 GB VRAM).",
                 "Avvii il server locale (Developer → Start Server, porta 1234).",
                 "Poi prema «Rileva di nuovo»: JARVIS si collegherà da solo."]
    elif not found["models_exposed"]:
        guide = ["LM Studio risponde ma nessun modello è esposto: carichi un modello e riavvii il server locale."]
    return {"found": bool(found), "endpoint": found["base_url"] if found else None,
            "models_exposed": found["models_exposed"] if found else [],
            "probes": probes, "process": proc, "executable": exe, "model_folders": folders,
            "platform": platform.system(), "first_run_guide": guide}
