"""Motore di inferenza autonomo JARVIS: llama.cpp supervisionato, CUDA, budget VRAM.

Nessuna dipendenza da LM Studio. llama-server è un processo interno gestito da JARVIS:
binario incluso nell'installer (packaging/windows) o scaricato/verificato al primo avvio
dalle release ufficiali ggml-org/llama.cpp. Carico/scarico dinamico, watchdog, idle unload.
"""
from __future__ import annotations
import json, os, platform, shutil, socket, subprocess, threading, time, zipfile
from pathlib import Path
from typing import Any, Iterator
import httpx
from .models import CatalogModel, ModelManager
from .monitor import gpu_status, system_snapshot

LLAMA_RELEASE_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"

def hardware() -> dict[str, Any]:
    snap = system_snapshot(top_processes=0)
    gpu = snap["gpu"]
    return {"platform": platform.platform(), "cpu_cores": snap["cpu"]["cores_logical"],
            "ram_total_gb": snap["ram"]["total_gb"], "ram_available_gb": snap["ram"]["available_gb"],
            "gpu": gpu, "cuda_expected": bool(gpu.get("available") and "NVIDIA" in gpu.get("name","").upper()),
            "fallback": "CPU dichiarato se CUDA/binario CUDA non disponibile."}

def _free_port() -> int:
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); return int(s.getsockname()[1])

class LlamaServerProcess:
    def __init__(self, binary: Path, model: CatalogModel, model_path: Path, mmproj: Path | None,
                 ctx: int, gpu_layers: int, threads: int):
        self.binary, self.model, self.model_path, self.mmproj = binary, model, model_path, mmproj
        self.ctx, self.gpu_layers, self.threads = ctx, gpu_layers, threads
        self.port = _free_port(); self.proc: subprocess.Popen | None = None
        self.started_at = 0.0; self.last_used = time.time(); self.restarts = 0
        self.tokens_generated = 0; self.generation_seconds = 0.0
    @property
    def base_url(self): return f"http://127.0.0.1:{self.port}/v1"
    def start(self, wait_seconds: float = 120.0) -> dict:
        cmd = [str(self.binary), "-m", str(self.model_path), "--host", "127.0.0.1",
               "--port", str(self.port), "-c", str(self.ctx), "-ngl", str(self.gpu_layers),
               "-t", str(self.threads), "--jinja"]
        if self.mmproj: cmd += ["--mmproj", str(self.mmproj)]
        flags = subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=flags)
        self.started_at = time.time(); deadline = time.time() + wait_seconds
        while time.time() < deadline:
            if self.proc.poll() is not None:
                return {"ok": False, "error": f"llama-server terminato con codice {self.proc.returncode} (modello {self.model.id})."}
            try:
                with httpx.Client(timeout=2) as c:
                    if c.get(f"http://127.0.0.1:{self.port}/health").status_code == 200:
                        self.last_used = time.time(); return {"ok": True, "port": self.port}
            except Exception: time.sleep(0.5)
        self.stop(); return {"ok": False, "error": "Timeout avvio llama-server."}
    def alive(self) -> bool: return bool(self.proc and self.proc.poll() is None)
    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try: self.proc.wait(timeout=10)
            except Exception: self.proc.kill()
        self.proc = None
    def status(self) -> dict:
        tps = round(self.tokens_generated/self.generation_seconds,1) if self.generation_seconds else None
        return {"model": self.model.id, "alive": self.alive(), "port": self.port,
                "ctx": self.ctx, "gpu_layers": self.gpu_layers, "vram_est_gb": self.model.vram_gb_est,
                "tokens_generated": self.tokens_generated, "tokens_per_second_measured": tps,
                "restarts": self.restarts, "idle_seconds": round(time.time()-self.last_used)}

class InferenceEngine:
    def __init__(self, models: ModelManager, security=None, bin_dir: str | Path = "data/bin",
                 vram_budget_gb: float = 13.5, idle_unload_seconds: float = 900.0):
        self.models, self.security = models, security
        self.bin_dir = Path(bin_dir); self.bin_dir.mkdir(parents=True, exist_ok=True)
        self.vram_budget_gb = vram_budget_gb; self.idle_unload_seconds = idle_unload_seconds
        self.servers: dict[str, LlamaServerProcess] = {}; self._lock = threading.RLock()
        self.config: dict[str, dict[str, Any]] = {}  # model_id -> {ctx,gpu_layers,temperature}
        self._watchdog_stop = threading.Event(); self._watchdog: threading.Thread | None = None
    # binario
    def find_binary(self) -> Path | None:
        names = ["llama-server.exe", "llama-server"]
        roots = [self.bin_dir, Path("packaging/windows/bin"), Path("bin")]
        for root in roots:
            for name in names:
                for p in root.rglob(name) if root.is_dir() else []:
                    return p
        found = shutil.which("llama-server")
        return Path(found) if found else None
    def binary_status(self) -> dict:
        b = self.find_binary()
        return {"installed": bool(b), "path": str(b) if b else None,
                "source": "incluso nell'installer o scaricato verificato al primo avvio dalle release ggml-org/llama.cpp"}
    def download_binary(self) -> dict:
        """Scarica build Windows CUDA (o CPU) da release ufficiale; verifica via API GitHub digest se presente."""
        if platform.system() != "Windows":
            return {"ok": False, "error": "Download binario CUDA previsto su Windows; qui dichiaro non eseguito."}
        try:
            with httpx.Client(timeout=30, follow_redirects=True) as c:
                rel = c.get(LLAMA_RELEASE_API, headers={"User-Agent":"JARVIS-local"}); rel.raise_for_status()
                assets = rel.json().get("assets", [])
                cuda = next((a for a in assets if "win" in a["name"].lower() and "cuda" in a["name"].lower()
                             and a["name"].endswith(".zip") and "cudart" not in a["name"].lower()), None)
                cudart = next((a for a in assets if "cudart" in a["name"].lower() and a["name"].endswith(".zip")), None)
                cpu = next((a for a in assets if "win" in a["name"].lower() and "cpu" in a["name"].lower()
                            and a["name"].endswith(".zip")), None)
                chosen = cuda or cpu
                if not chosen: return {"ok": False, "error": "Nessun asset Windows trovato nella release llama.cpp."}
                for asset in [a for a in (chosen, cudart if cuda else None) if a]:
                    dest = self.bin_dir / asset["name"]
                    with c.stream("GET", asset["browser_download_url"]) as r:
                        r.raise_for_status()
                        with dest.open("wb") as fh:
                            for chunk in r.iter_bytes(1024*512): fh.write(chunk)
                    digest = asset.get("digest") or ""
                    if digest.startswith("sha256:"):
                        actual = ModelManager.sha256_file(dest)
                        if actual != digest[7:]:
                            dest.unlink(missing_ok=True)
                            return {"ok": False, "error": f"Hash binario {asset['name']} non corrispondente: rifiutato."}
                    with zipfile.ZipFile(dest) as z: z.extractall(self.bin_dir)
            b = self.find_binary()
            return {"ok": bool(b), "path": str(b) if b else None, "cuda_build": bool(cuda),
                    "fallback_cpu": not bool(cuda)}
        except Exception as exc:
            return {"ok": False, "error": f"Download llama.cpp fallito: {exc}"}
    # carico/scarico con budget
    def loaded_vram_est(self) -> float:
        return sum(s.model.vram_gb_est for s in self.servers.values() if s.alive())
    def ensure_loaded(self, model_id: str) -> dict:
        with self._lock:
            existing = self.servers.get(model_id)
            if existing and existing.alive():
                existing.last_used = time.time(); return {"ok": True, "already_loaded": True, **existing.status()}
            model = self.models.get(model_id)
            path = self.models.dir / model.file
            if not path.is_file():
                return {"ok": False, "error": f"Modello {model.name} non installato, signore. Può scaricarlo dalla sezione Modelli.",
                        "needs_download": model_id}
            binary = self.find_binary()
            if not binary:
                return {"ok": False, "error": "Runtime llama.cpp non presente: primo avvio guidato lo scarica e verifica.",
                        "needs_binary": True}
            # Budget VRAM: scarica i modelli meno recenti finché rientra.
            while self.loaded_vram_est() + model.vram_gb_est > self.vram_budget_gb and self.servers:
                victim = min(self.servers.values(), key=lambda s: s.last_used)
                victim.stop(); del self.servers[victim.model.id]
                if self.security: self.security.audit("model.unload_budget", "ok", {"model": victim.model.id})
            cfg = self.config.get(model_id, {})
            hw = hardware()
            gpu_layers = int(cfg.get("gpu_layers", 999 if hw["cuda_expected"] else 0))
            mmproj = self.models.dir / model.mmproj_file if model.mmproj_file else None
            server = LlamaServerProcess(binary, model, path, mmproj if mmproj and mmproj.is_file() else None,
                                        int(cfg.get("ctx", min(model.context, 16384))), gpu_layers,
                                        int(cfg.get("threads", max(4, (os.cpu_count() or 8)//2))))
            out = server.start()
            if not out.get("ok"): return out
            self.servers[model_id] = server
            if self.security: self.security.audit("model.load", "ok", {"model": model_id, "gpu_layers": gpu_layers})
            return {"ok": True, **server.status()}
    def unload(self, model_id: str) -> dict:
        with self._lock:
            s = self.servers.pop(model_id, None)
            if s: s.stop()
            return {"ok": True, "unloaded": model_id, "was_loaded": bool(s)}
    def unload_idle(self) -> list[str]:
        now = time.time(); out = []
        with self._lock:
            for mid, s in list(self.servers.items()):
                if now - s.last_used > self.idle_unload_seconds:
                    s.stop(); del self.servers[mid]; out.append(mid)
        return out
    # watchdog
    def start_watchdog(self, interval: float = 10.0) -> None:
        if self._watchdog and self._watchdog.is_alive(): return
        def loop():
            while not self._watchdog_stop.wait(interval):
                with self._lock: items = list(self.servers.items())
                for mid, s in items:
                    if not s.alive():
                        s.restarts += 1
                        if self.security: self.security.audit("inference.watchdog_restart", "attempt", {"model": mid})
                        out = s.start()
                        if not out.get("ok"):
                            with self._lock: self.servers.pop(mid, None)
                self.unload_idle()
        self._watchdog = threading.Thread(target=loop, daemon=True, name="jarvis-watchdog")
        self._watchdog.start()
    def stop_all(self) -> None:
        self._watchdog_stop.set()
        with self._lock:
            for s in self.servers.values(): s.stop()
            self.servers.clear()
    # chat
    def chat(self, model_id: str, messages: list[dict], temperature: float = 0.4) -> dict:
        loaded = self.ensure_loaded(model_id)
        if not loaded.get("ok"): return loaded
        server = self.servers[model_id]; t0 = time.monotonic()
        try:
            with httpx.Client(timeout=180) as c:
                r = c.post(f"{server.base_url}/chat/completions",
                           json={"model": model_id, "messages": messages, "temperature": temperature})
                r.raise_for_status(); data = r.json()
            msg = data["choices"][0]["message"]; usage = data.get("usage", {})
            server.tokens_generated += int(usage.get("completion_tokens") or 0)
            server.generation_seconds += time.monotonic() - t0; server.last_used = time.time()
            return {"ok": True, "content": msg.get("content",""), "tool_calls": msg.get("tool_calls") or [],
                    "usage": usage, "latency_seconds": round(time.monotonic()-t0,3), "model": model_id}
        except Exception as exc:
            return {"ok": False, "error": f"Inferenza locale fallita ({model_id}): {exc}"}
    def chat_stream(self, model_id: str, messages: list[dict], temperature: float = 0.4) -> Iterator[dict]:
        loaded = self.ensure_loaded(model_id)
        if not loaded.get("ok"): yield {"type":"error","error":loaded.get("error","Modello non disponibile.")}; return
        server = self.servers[model_id]; t0 = time.monotonic()
        try:
            with httpx.Client(timeout=180) as c:
                with c.stream("POST", f"{server.base_url}/chat/completions",
                              json={"model":model_id,"messages":messages,"temperature":temperature,"stream":True}) as r:
                    r.raise_for_status()
                    for line in r.iter_lines():
                        if not line.startswith("data:"): continue
                        payload = line[5:].strip()
                        if payload == "[DONE]": break
                        try: data = json.loads(payload)
                        except json.JSONDecodeError: continue
                        delta = (data.get("choices") or [{}])[0].get("delta", {})
                        if delta.get("content"): yield {"type":"delta","content":delta["content"]}
            server.generation_seconds += time.monotonic()-t0; server.last_used = time.time()
            yield {"type":"done"}
        except Exception as exc:
            yield {"type":"error","error":f"Inferenza locale fallita: {exc}"}
    def status(self) -> dict:
        return {"hardware": hardware(), "binary": self.binary_status(),
                "vram_budget_gb": self.vram_budget_gb, "vram_loaded_est_gb": round(self.loaded_vram_est(),2),
                "loaded": [s.status() for s in self.servers.values()],
                "idle_unload_seconds": self.idle_unload_seconds,
                "lm_studio": "adattatore opzionale disattivato, mai dipendenza"}
