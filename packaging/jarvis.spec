# PyInstaller: client Windows JARVIS (core locale + GUI PWA + tray opzionale)
from PyInstaller.utils.hooks import collect_submodules
datas = [("../jarvis/system/ui.html", "jarvis/system")]
hidden = collect_submodules("jarvis.system") + ["uvicorn.logging", "uvicorn.loops.auto",
          "uvicorn.protocols.http.auto", "uvicorn.protocols.websockets.auto"]
a = Analysis(["../jarvis/desktop_app.py"], pathex=[".."], datas=datas,
             hiddenimports=hidden, excludes=["torch", "sentence_transformers"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="JARVIS", console=False)
coll = COLLECT(exe, a.binaries, a.datas, name="JARVIS")
