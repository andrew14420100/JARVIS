"""Action Engine: strumenti reali guardati. Su non-Windows: errore strutturato, mai successo finto."""
from __future__ import annotations
import os, platform, shutil, subprocess, webbrowser
from pathlib import Path
from typing import Any
from .security import Permission, SecurityEngine

POWERSHELL_ALLOWLIST = ("Get-Process","Get-Service","Get-ComputerInfo","Get-Volume","Get-NetAdapter","Get-Date","whoami","hostname")

class ActionEngine:
    def __init__(self, security: SecurityEngine):
        self.security = security; self.is_windows = platform.system() == "Windows"
    def _guard(self, action: str, perm: Permission, token: str = "") -> dict | None:
        ok, why = self.security.authorize(action, perm, token)
        return None if ok else {"ok": False, "action": action, "error": why, "needs_confirmation": self.security.requires_confirmation(action)}
    def _not_windows(self, action: str) -> dict:
        return {"ok": False, "action": action, "platform": platform.system(),
                "error": "Azione disponibile solo sul PC Windows di Andrea; qui non è stata eseguita."}
    def open_url(self, url: str) -> dict:
        if not url.startswith(("http://","https://")): return {"ok": False, "error": "URL non valido."}
        if (g := self._guard("open_url", Permission.NETWORK)): return g
        opened = webbrowser.open(url)
        self.security.audit("open_url", "ok" if opened else "failed", {"url": url})
        return {"ok": bool(opened), "action": "open_url", "url": url}
    def open_path(self, path: str) -> dict:
        p = Path(path).expanduser()
        if not p.exists(): return {"ok": False, "error": f"Percorso inesistente: {p}"}
        if (g := self._guard("open_path", Permission.EXECUTE)): return g
        try:
            if self.is_windows: os.startfile(str(p))  # type: ignore[attr-defined]
            elif platform.system() == "Darwin": subprocess.Popen(["open", str(p)])
            else: subprocess.Popen(["xdg-open", str(p)])
            self.security.audit("open_path", "ok", {"path": str(p)}); return {"ok": True, "path": str(p)}
        except Exception as exc: return {"ok": False, "error": str(exc)}
    def open_app(self, name: str) -> dict:
        if (g := self._guard("open_app", Permission.EXECUTE)): return g
        exe = shutil.which(name)
        if self.is_windows:
            try:
                subprocess.Popen(exe or name, shell=exe is None)
                self.security.audit("open_app", "ok", {"name": name}); return {"ok": True, "app": name}
            except Exception as exc: return {"ok": False, "error": str(exc)}
        if not exe: return {**self._not_windows("open_app"), "detail": f"«{name}» non trovato nel PATH di questa macchina."}
        subprocess.Popen([exe]); return {"ok": True, "app": name, "exe": exe}
    def search_files(self, query: str, root: str = "", limit: int = 50) -> dict:
        base = Path(root).expanduser() if root else Path.home()
        if not base.is_dir(): return {"ok": False, "error": f"Cartella inesistente: {base}"}
        hits = []
        for p in base.rglob("*"):
            if query.lower() in p.name.lower():
                hits.append({"path": str(p), "is_dir": p.is_dir(),
                             "size": p.stat().st_size if p.is_file() else None})
                if len(hits) >= limit: break
        return {"ok": True, "root": str(base), "results": hits, "count": len(hits)}
    def powershell(self, command: str, confirmation_token: str = "") -> dict:
        first = (command or "").strip().split(" ")[0]
        if first not in POWERSHELL_ALLOWLIST:
            return {"ok": False, "error": f"Comando non in allowlist ({', '.join(POWERSHELL_ALLOWLIST)}), signore."}
        if (g := self._guard("powershell", Permission.SYSTEM, confirmation_token)): return g
        if not self.is_windows: return self._not_windows("powershell")
        out = subprocess.run(["powershell","-NoProfile","-Command",command], capture_output=True, text=True, timeout=60)
        self.security.audit("powershell", "ok" if out.returncode==0 else "failed", {"command": command[:200]})
        return {"ok": out.returncode == 0, "stdout": out.stdout[-8000:], "stderr": out.stderr[-2000:]}
    def kill_process(self, pid: int, confirmation_token: str = "") -> dict:
        if (g := self._guard("kill_process", Permission.SYSTEM, confirmation_token)): return g
        import psutil
        try:
            p = psutil.Process(int(pid)); name = p.name(); p.terminate(); p.wait(timeout=5)
            self.security.audit("kill_process", "ok", {"pid": pid, "name": name})
            return {"ok": True, "pid": pid, "name": name}
        except Exception as exc: return {"ok": False, "error": str(exc)}
    def set_volume(self, percent: int, confirmation_token: str = "") -> dict:
        if not self.is_windows: return self._not_windows("set_volume")
        if (g := self._guard("set_volume", Permission.SYSTEM, confirmation_token)): return g
        # Endpoint audio Windows via PowerShell + AudioDeviceCmdlets se presente; altrimenti onesto.
        script = f"if (Get-Command Set-AudioDevice -ErrorAction SilentlyContinue) {{ Set-AudioDevice -PlaybackVolume {int(percent)} }} else {{ exit 3 }}"
        out = subprocess.run(["powershell","-NoProfile","-Command",script], capture_output=True, text=True, timeout=30)
        if out.returncode == 3:
            return {"ok": False, "error": "Modulo AudioDeviceCmdlets non installato: volume non modificato."}
        return {"ok": out.returncode == 0, "percent": int(percent), "stderr": out.stderr[-500:]}
    def catalog(self) -> list[dict[str, Any]]:
        return [
            {"action":"open_url","permission":"network","confirmation":False},
            {"action":"open_path","permission":"execute","confirmation":False},
            {"action":"open_app","permission":"execute","confirmation":False},
            {"action":"search_files","permission":"read","confirmation":False},
            {"action":"powershell","permission":"system","confirmation":True,"allowlist":list(POWERSHELL_ALLOWLIST)},
            {"action":"kill_process","permission":"system","confirmation":True},
            {"action":"set_volume","permission":"system","confirmation":False,"windows_only":True},
        ]
