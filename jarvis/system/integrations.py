"""Integrazioni modulari on/off: connettori reali o stato onesto dichiarato."""
from __future__ import annotations
import platform, shutil, subprocess
from pathlib import Path
from typing import Any
import httpx
from .integrations_adapters import AdapterRegistry
from .net import http_client

class Integrations:
    def __init__(self, memory, security, adapters: AdapterRegistry | None = None):
        self.memory, self.security = memory, security
        # Adapter reali con health autenticata; interruttori on/off condivisi.
        self.adapters = adapters or AdapterRegistry(
            enabled_fn=lambda name: self._enabled(name))
    def _enabled(self, name: str) -> bool:
        return bool(self.memory.get_setting(f"integration.{name}", True))
    def set_enabled(self, name: str, enabled: bool) -> dict:
        if name not in self.catalog_names(): raise ValueError(name)
        self.memory.set_setting(f"integration.{name}", bool(enabled))
        self.security.audit(f"integration.{name}", "enabled" if enabled else "disabled")
        return {"name": name, "enabled": bool(enabled)}
    @staticmethod
    def catalog_names() -> list[str]:
        return ["github","vscode","powershell","browser","flixit","gimzzy","llamacpp","cloud_providers","calendar","email","smart_home",
                "telegram","discord","whatsapp","cloudflare","gmail","google-calendar","google-drive","aws","oracle"]
    def status(self) -> list[dict[str, Any]]:
        git = shutil.which("git"); code = shutil.which("code")
        ps = shutil.which("powershell") or shutil.which("pwsh")
        def repo_info(path: str) -> dict:
            p = Path(path).expanduser()
            return {"path": str(p), "present": p.is_dir()}
        items = [
            {"name":"github","enabled":self._enabled("github"),"available":bool(git),
             "detail":f"git: {git}" if git else "git non nel PATH. API GitHub richiede token dell'utente, mai chiesto in chat."},
            {"name":"vscode","enabled":self._enabled("vscode"),"available":bool(code),
             "detail":f"code: {code}" if code else "VS Code CLI non nel PATH di questa macchina."},
            {"name":"powershell","enabled":self._enabled("powershell"),"available":bool(ps),
             "detail":ps or "PowerShell assente (atteso su Windows). Solo comandi allowlist con conferma."},
            {"name":"browser","enabled":self._enabled("browser"),"available":True,
             "detail":"Apertura URL reali via browser predefinito."},
            {"name":"flixit","enabled":self._enabled("flixit"),"available":True,
             "detail":"Progetto FlixIT/doveguardarlo.eu nel Knowledge Graph; azioni repo via agente Coding + conferme.",
             **repo_info("~/workspace/jarvis-desktop")},
            {"name":"gimzzy","enabled":self._enabled("gimzzy"),"available":True,
             "detail":"GIMZZY Launcher nel Knowledge Graph; build/release via agente Coding + conferme."},
            {"name":"llamacpp","enabled":self._enabled("llamacpp"),"available":True,
             "detail":"Motore llama.cpp integrato e modelli propri (acceleratore locale): /api/system/models."},
            {"name":"cloud_providers","enabled":self._enabled("cloud_providers"),"available":True,
             "detail":"Cervello cloud 24/7 con rotazione provider gratuiti e quote: /api/system/cloud."},
            {"name":"calendar","enabled":self._enabled("calendar"),"available":False,
             "detail":"Non collegato: richiede account/calendario di Andrea. Nessuna simulazione."},
            {"name":"email","enabled":self._enabled("email"),"available":False,
             "detail":"Non collegata: richiede account email di Andrea. Nessuna simulazione."},
            {"name":"smart_home","enabled":self._enabled("smart_home"),"available":False,
             "detail":"Nessun dispositivo configurato. Integrazione futura dichiarata."},
        ]
        for adapter in self.adapters.status():
            items.append({"name": adapter["name"], "enabled": adapter["enabled"],
                          "available": adapter["state"] == "operativa",
                          "state": adapter["state"], "detail": adapter["detail"],
                          "missing_env": adapter["missing_env"]})
        return items
    # --- adapter reali: health autenticata / invio (modulo B) ---
    def adapter_status(self, probe: bool = False) -> list[dict]:
        """Stato adapter; probe=True esegue le health autenticate reali."""
        return self.adapters.status(probe=probe)
    def adapter_health(self, name: str) -> dict:
        if name not in self.adapters.names():
            raise ValueError(f"Integrazione sconosciuta: {name}")
        result = self.adapters.health(name)
        self.security.audit(f"integration.{name}.health", result["state"])
        return result
    def send(self, channel: str, recipient: str, text: str,
             subject: str = "") -> dict:
        """Invio reale via adapter (telegram/discord/whatsapp/gmail)."""
        result = self.adapters.send(channel, recipient, text, subject)
        self.security.audit(f"integration.{channel}.send",
                            "ok" if result.get("ok") else
                            f"errore: {result.get('error', '')[:120]}")
        return result
    def github_repo(self, owner: str, repo: str) -> dict:
        if not self._enabled("github"): return {"ok": False, "error": "Integrazione GitHub disattivata, signore."}
        return self.adapters.get("github").repo(owner, repo)
    def open_vscode(self, path: str) -> dict:
        if not self._enabled("vscode"): return {"ok": False, "error": "Integrazione VS Code disattivata."}
        code = shutil.which("code")
        if not code: return {"ok": False, "error": "VS Code CLI non trovato su questa macchina."}
        if not Path(path).expanduser().exists(): return {"ok": False, "error": "Percorso inesistente."}
        subprocess.Popen([code, str(Path(path).expanduser())])
        return {"ok": True, "path": path}
