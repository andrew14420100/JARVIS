"""Catalogo modelli GGUF curato + download autonomo con ripresa e verifica SHA-256.

Hash e dimensioni verificati dall'API Hugging Face (tree LFS oid) il 2026-12-21.
Nessun modello viene scaricato senza azione esplicita o primo avvio guidato approvato.
"""
from __future__ import annotations
import hashlib, json, shutil, threading, time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
import httpx
from .net import http_client

@dataclass(frozen=True)
class CatalogModel:
    id: str; name: str; role: str; repo: str; file: str; size: int; sha256: str
    license: str; context: int; vram_gb_est: float; mmproj_file: str = ""; mmproj_sha256: str = ""; mmproj_size: int = 0
    @property
    def url(self): return f"https://huggingface.co/{self.repo}/resolve/main/{self.file}"
    @property
    def mmproj_url(self): return f"https://huggingface.co/{self.repo}/resolve/main/{self.mmproj_file}" if self.mmproj_file else ""
    def as_dict(self): return {**self.__dict__, "url": self.url}

CATALOG: list[CatalogModel] = [
 CatalogModel("qwen25-05b-emergency","Qwen2.5 0.5B Instruct Q4_K_M (emergenza server)","emergenza CPU server remoto, indipendente dal PC","Qwen/Qwen2.5-0.5B-Instruct-GGUF","qwen2.5-0.5b-instruct-q4_k_m.gguf",491400032,"74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db","Apache-2.0",32768,0.8),
 CatalogModel("qwen3-4b","Qwen3 4B Q4_K_M","fast/conversazione rapida","Qwen/Qwen3-4B-GGUF","Qwen3-4B-Q4_K_M.gguf",2497280256,"7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5","Apache-2.0",40960,3.2),
 CatalogModel("qwen3-8b","Qwen3 8B Q4_K_M","conversazione/ragionamento","Qwen/Qwen3-8B-GGUF","Qwen3-8B-Q4_K_M.gguf",5027783488,"d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785","Apache-2.0",40960,6.0),
 CatalogModel("ministral-8b","Ministral 8B Instruct Q4_K_M","conversazione IT/multilingue","bartowski/Ministral-8B-Instruct-2410-GGUF","Ministral-8B-Instruct-2410-Q4_K_M.gguf",4911500096,"bbe8d91c196491b1802b20aba121d2ef38945a8e6c6c6a8710bfd2ef393fe73f","Mistral Research License (verificare uso)",131072,5.8),
 CatalogModel("qwen3-14b","Qwen3 14B Q4_K_M","ragionamento avanzato","Qwen/Qwen3-14B-GGUF","Qwen3-14B-Q4_K_M.gguf",9001752960,"500a8806e85ee9c83f3ae08420295592451379b4f8cf2d0f41c15dffeb6b81f0","Apache-2.0",40960,10.5),
 CatalogModel("qwen25-coder-14b","Qwen2.5 Coder 14B Q4_K_M","programmazione","Qwen/Qwen2.5-Coder-14B-Instruct-GGUF","qwen2.5-coder-14b-instruct-q4_k_m.gguf",8988110272,"c1e659736d89ac1065fb495330fb824d94001974a4bfa78e7270e43476a8d940","Apache-2.0",32768,10.5),
 CatalogModel("qwen25-vl-7b","Qwen2.5 VL 7B Q4_K_M","visione schermo/immagini","ggml-org/Qwen2.5-VL-7B-Instruct-GGUF","Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf",4683072032,"9258bf05b12686d097ff3b6b18d968ab393649780aa2b3cd67fec43d50554392","Apache-2.0",32768,6.5,
              "mmproj-Qwen2.5-VL-7B-Instruct-Q8_0.gguf","2ddb555391bae966e412deab9e07b58afa18bcc06930ba0f1c78a3695ab9e506",853119712),
 CatalogModel("nomic-embed","Nomic Embed Text v1.5 Q8","embedding memoria semantica","nomic-ai/nomic-embed-text-v1.5-GGUF","nomic-embed-text-v1.5.Q8_0.gguf",146146432,"3e24342164b3d94991ba9692fdc0dd08e3fd7362e0aacc396a9a5c54a544c3b7","Apache-2.0",8192,0.3),
]

class ModelManager:
    def __init__(self, models_dir: str | Path = "data/models", security=None):
        self.dir = Path(models_dir); self.dir.mkdir(parents=True, exist_ok=True)
        self.security = security; self._lock = threading.RLock()
        self.progress: dict[str, dict[str, Any]] = {}
    def catalog(self) -> list[dict]:
        out = []
        for m in CATALOG:
            p = self.dir / m.file
            out.append({**m.as_dict(), "installed": p.is_file() and p.stat().st_size == m.size,
                        "partial_bytes": (self.dir/(m.file+".part")).stat().st_size if (self.dir/(m.file+".part")).exists() else 0,
                        "progress": self.progress.get(m.id)})
        return out
    def get(self, model_id: str) -> CatalogModel:
        for m in CATALOG:
            if m.id == model_id: return m
        raise ValueError(f"Modello non in catalogo: {model_id}")
    def installed(self) -> list[CatalogModel]:
        return [m for m in CATALOG if (self.dir/m.file).is_file() and (self.dir/m.file).stat().st_size == m.size]
    def disk(self) -> dict:
        u = shutil.disk_usage(self.dir)
        return {"path": str(self.dir), "free_gb": round(u.free/1e9,2), "total_gb": round(u.total/1e9,2)}
    @staticmethod
    def sha256_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024*1024), b""): h.update(chunk)
        return h.hexdigest()
    def _download_one(self, url: str, filename: str, size: int, sha: str,
                      progress: Callable[[dict], None] | None = None) -> Path:
        dest = self.dir / filename; part = self.dir / (filename + ".part")
        if dest.is_file() and dest.stat().st_size == size and self.sha256_file(dest) == sha:
            return dest
        free = shutil.disk_usage(self.dir).free
        if free < size + 512*1024*1024:
            raise RuntimeError(f"Spazio insufficiente: servono {size/1e9:.1f} GB, liberi {free/1e9:.1f} GB.")
        start = part.stat().st_size if part.exists() else 0
        if start == size and self.sha256_file(part) == sha:
            part.rename(dest); return dest
        if start > size:
            part.unlink(); start = 0
        headers = {"Range": f"bytes={start}-"} if start else {}
        with http_client(timeout=httpx.Timeout(60, read=120), follow_redirects=True) as c:
            with c.stream("GET", url, headers=headers) as r:
                if start and r.status_code == 200:  # server ignora Range: ricomincia
                    start = 0
                r.raise_for_status()
                mode = "ab" if start else "wb"; done = start; t0 = time.time()
                with part.open(mode) as fh:
                    for chunk in r.iter_bytes(1024*512):
                        fh.write(chunk); done += len(chunk)
                        if progress: progress({"downloaded": done, "total": size,
                            "percent": round(100*done/size,1) if size else 0,
                            "mb_per_s": round((done-start)/max(0.1,time.time()-t0)/1e6,2)})
        if part.stat().st_size != size:
            raise RuntimeError(f"Dimensione inattesa per {filename}: {part.stat().st_size} != {size} (parziale conservato per ripresa).")
        actual = self.sha256_file(part)
        if actual != sha:
            part.rename(self.dir/(filename+".bad"))
            raise RuntimeError(f"SHA-256 non corrispondente per {filename}: file rifiutato e rinominato .bad.")
        part.rename(dest)
        if self.security: self.security.audit("model.download", "verified", {"file": filename, "sha256": sha})
        return dest
    def download(self, model_id: str) -> dict:
        m = self.get(model_id)
        self.progress[m.id] = {"state": "downloading", "percent": 0}
        try:
            path = self._download_one(m.url, m.file, m.size, m.sha256,
                                      lambda p: self.progress.__setitem__(m.id, {"state":"downloading", **p}))
            mmproj = None
            if m.mmproj_file:
                mmproj = str(self._download_one(m.mmproj_url, m.mmproj_file, m.mmproj_size, m.mmproj_sha256))
            self.progress[m.id] = {"state": "installed", "percent": 100}
            return {"ok": True, "model": m.id, "path": str(path), "mmproj": mmproj, "verified_sha256": True}
        except Exception as exc:
            self.progress[m.id] = {"state": "error", "error": str(exc)}
            return {"ok": False, "model": m.id, "error": str(exc)}
    def remove(self, model_id: str, confirmation_token: str = "") -> dict:
        m = self.get(model_id)
        if self.security and not self.security.consume_confirmation(confirmation_token, "delete_file"):
            return {"ok": False, "error": "Rimozione modello richiede conferma, signore.", "needs_confirmation": True}
        removed = []
        for f in [m.file, m.mmproj_file]:
            if f and (self.dir/f).exists(): (self.dir/f).unlink(); removed.append(f)
        return {"ok": True, "removed": removed}
    def check_updates(self) -> dict:
        """Confronta hash catalogo con Hugging Face tree API; nessun download automatico."""
        out = []
        for m in CATALOG:
            try:
                with http_client(timeout=15) as c:
                    r = c.get(f"https://huggingface.co/api/models/{m.repo}/tree/main")
                    r.raise_for_status()
                    entry = next((x for x in r.json() if x.get("path") == m.file), None)
                remote_sha = (entry or {}).get("lfs", {}).get("oid")
                out.append({"id": m.id, "catalog_sha256": m.sha256, "remote_sha256": remote_sha,
                            "update_available": bool(remote_sha and remote_sha != m.sha256)})
            except Exception as exc:
                out.append({"id": m.id, "error": str(exc), "update_available": None})
        return {"models": out}
