"""Aggiornamenti verificati: release GitHub, hash SHA-256 dal manifesto, conferma, rollback.

Mai aggiornamento silenzioso non verificato: download solo dopo conferma, verifica hash
obbligatoria prima dell'installazione, copia di rollback della versione precedente.
"""
from __future__ import annotations
import hashlib, json, platform, re, shutil, subprocess
from pathlib import Path
from typing import Any
import httpx
from .net import http_client

REPO = "andrew14420100/JARVIS"

def _ver(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4]) or (0,)

class Updater:
    def __init__(self, current_version: str, security, download_dir: str | Path = "data/updates"):
        self.current = current_version; self.security = security
        self.dir = Path(download_dir); self.dir.mkdir(parents=True, exist_ok=True)
    def check(self) -> dict[str, Any]:
        try:
            with http_client(timeout=12) as c:
                r = c.get(f"https://api.github.com/repos/{REPO}/releases/latest",
                          headers={"Accept":"application/vnd.github+json","User-Agent":"JARVIS-local"})
                if r.status_code == 404:
                    return {"ok": True, "update_available": False, "current": self.current,
                            "note": "Nessuna release pubblicata ancora su GitHub, signore."}
                r.raise_for_status(); d = r.json()
        except Exception as exc:
            return {"ok": False, "error": f"Controllo aggiornamenti fallito: {exc}", "current": self.current}
        latest = d.get("tag_name","").lstrip("v")
        assets = [{"name":a["name"],"url":a["browser_download_url"],"size":a["size"]} for a in d.get("assets",[])]
        installer = next((a for a in assets if a["name"].lower().endswith(".exe")), None)
        manifest = next((a for a in assets if a["name"].lower() in ("manifest.json","update-manifest.json")), None)
        return {"ok": True, "current": self.current, "latest": latest,
                "update_available": _ver(latest) > _ver(self.current),
                "installer": installer, "manifest": manifest, "assets": assets,
                "notes": (d.get("body") or "")[:2000]}
    @staticmethod
    def sha256_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024*1024), b""): h.update(chunk)
        return h.hexdigest()
    def download_and_verify(self, installer_url: str, manifest_url: str, confirmation_token: str = "") -> dict:
        if not self.security.consume_confirmation(confirmation_token, "install_software"):
            return {"ok": False, "error": "Download aggiornamento richiede la sua conferma, signore.",
                    "needs_confirmation": True}
        try:
            with http_client(timeout=60, follow_redirects=True) as c:
                manifest = c.get(manifest_url); manifest.raise_for_status()
                expected = (manifest.json().get("sha256") or "").lower()
                if not re.fullmatch(r"[0-9a-f]{64}", expected):
                    return {"ok": False, "error": "Manifesto senza SHA-256 valido: aggiornamento rifiutato."}
                name = installer_url.rsplit("/",1)[-1] or "JARVIS-Setup.exe"
                dest = self.dir / name
                with c.stream("GET", installer_url) as resp:
                    resp.raise_for_status()
                    with dest.open("wb") as fh:
                        for chunk in resp.iter_bytes(1024*256): fh.write(chunk)
        except Exception as exc:
            return {"ok": False, "error": f"Download fallito: {exc}"}
        actual = self.sha256_file(dest)
        if actual != expected:
            dest.unlink(missing_ok=True)
            self.security.audit("update.verify", "hash_mismatch", {"expected": expected, "actual": actual})
            return {"ok": False, "error": "Hash non corrispondente: file eliminato, aggiornamento rifiutato, signore."}
        self.security.audit("update.verify", "ok", {"file": str(dest), "sha256": actual})
        return {"ok": True, "installer": str(dest), "sha256": actual, "verified": True}
    def install(self, installer: str, confirmation_token: str = "") -> dict:
        if platform.system() != "Windows":
            return {"ok": False, "error": "Installazione possibile solo sul PC Windows, signore."}
        if not self.security.consume_confirmation(confirmation_token, "install_software"):
            return {"ok": False, "error": "Installazione richiede la sua conferma esplicita, signore.",
                    "needs_confirmation": True}
        path = Path(installer)
        if not path.is_file(): return {"ok": False, "error": "Installer non trovato."}
        backup = self.dir / "rollback"; backup.mkdir(exist_ok=True)
        current_exe = Path(shutil.which("JARVIS") or "")
        if current_exe.is_file():
            shutil.copy2(current_exe, backup / current_exe.name)
        subprocess.Popen([str(path), "/SILENT", "/NORESTART"])
        self.security.audit("update.install", "started", {"installer": str(path)})
        return {"ok": True, "started": True, "rollback_dir": str(backup)}
