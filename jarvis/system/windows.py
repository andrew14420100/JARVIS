"""Windows: avvio automatico configurabile, tray, indicatore microfono.

Su non-Windows ogni funzione restituisce stato onesto senza fingere.
Tray usa pystray se installato (extra [desktop]); altrimenti dichiarato.
"""
from __future__ import annotations
import importlib.util, os, platform, sys
from pathlib import Path
from typing import Any, Callable

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "JARVIS"

def is_windows() -> bool: return platform.system() == "Windows"

def autostart_status() -> dict[str, Any]:
    if not is_windows():
        return {"supported": False, "enabled": False, "platform": platform.system(),
                "note": "Avvio automatico Windows configurabile sul PC di Andrea."}
    import winreg  # type: ignore
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, APP_NAME)
        return {"supported": True, "enabled": True, "command": value}
    except FileNotFoundError:
        return {"supported": True, "enabled": False, "command": None}

def set_autostart(enabled: bool, command: str | None = None) -> dict[str, Any]:
    if not is_windows():
        return {"ok": False, "supported": False, "error": "Solo su Windows, signore."}
    import winreg  # type: ignore
    cmd = command or f'"{sys.executable}" -m jarvis.desktop_app'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled: winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try: winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError: pass
    return {"ok": True, "enabled": enabled, "command": cmd if enabled else None}

def tray_status() -> dict[str, Any]:
    return {"supported": is_windows(), "pystray_installed": importlib.util.find_spec("pystray") is not None,
            "note": "Icona tray con stato microfono, apri JARVIS, disattiva ascolto, esci."}

def run_tray(on_open: Callable[[], None], on_toggle_mic: Callable[[], bool],
             on_quit: Callable[[], None], mic_on: Callable[[], bool]) -> dict[str, Any]:
    if not is_windows() or importlib.util.find_spec("pystray") is None:
        return {"ok": False, "error": "Tray richiede Windows + pystray (extra [desktop]), signore."}
    import pystray  # type: ignore
    from PIL import Image, ImageDraw  # type: ignore
    img = Image.new("RGB", (64, 64), (4, 10, 20)); d = ImageDraw.Draw(img)
    d.ellipse([10,10,54,54], outline=(80,200,255), width=4); d.ellipse([26,26,38,38], fill=(160,230,255))
    def mic_label(item): return "Microfono: attivo (disattiva)" if mic_on() else "Microfono: disattivato (attiva)"
    menu = pystray.Menu(
        pystray.MenuItem("Apri JARVIS", lambda icon, item: on_open(), default=True),
        pystray.MenuItem(mic_label, lambda icon, item: (on_toggle_mic(), icon.update_menu())),
        pystray.MenuItem("Esci", lambda icon, item: (icon.stop(), on_quit())),
    )
    icon = pystray.Icon("JARVIS", img, "JARVIS — in ascolto" , menu)
    icon.run()
    return {"ok": True}
