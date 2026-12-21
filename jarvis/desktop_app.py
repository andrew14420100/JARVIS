"""Entry point desktop JARVIS: core headless 24/7 + GUI come client + tray.

- `python -m jarvis.desktop_app` avvia core+API su 127.0.0.1 e apre la GUI.
- `--headless` solo core (servizio/background, GUI chiusa, wake word attiva sul PC).
- `--tray` aggiunge icona tray Windows.
API locale/remota autenticata con token (JARVIS_API_TOKEN) per futuro server personale:
bind non-loopback rifiutato senza token.
"""
from __future__ import annotations
import argparse, os, secrets, threading, webbrowser
import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from jarvis.system.api import core, router as system_router

def build_app() -> FastAPI:
    app = FastAPI(title="JARVIS Personal Intelligence System", version="1.0.0")
    token = os.environ.get("JARVIS_API_TOKEN", "")
    @app.middleware("http")
    async def auth(request: Request, call_next):
        public = {"/api/system/ui", "/api/system/manifest.webmanifest", "/api/system/sw.js"}
        if token and request.url.path.startswith("/api/") and request.url.path not in public:
            given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
            if not secrets.compare_digest(given, token):
                return JSONResponse({"error": "Token API non valido."}, status_code=401)
        return await call_next(request)
    app.include_router(system_router)
    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse(url="/api/system/ui", status_code=307)
    @app.get("/healthz")
    def healthz():
        ops = core.ops.status()
        return {"ok": ops["db_integrity_ok"], "state": core.state,
                "models": core.router.available_models(),
                "uptime_seconds": ops["uptime_seconds"], "backups": ops["backup"]["count"]}
    return app

def main() -> None:
    ap = argparse.ArgumentParser(prog="jarvis")
    ap.add_argument("--host", default="127.0.0.1"); ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--headless", action="store_true"); ap.add_argument("--tray", action="store_true")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1") and not os.environ.get("JARVIS_API_TOKEN"):
        raise SystemExit("Bind remoto rifiutato senza JARVIS_API_TOKEN, signore.")
    core.inference.start_watchdog()
    core.backups.start_scheduler()  # backup automatici H24 con rotazione
    core.worker.start()  # attività in background anche a dispositivi spenti
    url = f"http://127.0.0.1:{args.port}/api/system/ui"
    if args.tray:
        from jarvis.system.windows import run_tray
        threading.Thread(target=lambda: run_tray(
            on_open=lambda: webbrowser.open(url),
            on_toggle_mic=lambda: setattr(core, "mic_enabled", not core.mic_enabled) or core.mic_enabled,
            on_quit=lambda: core.inference.stop_all(),
            mic_on=lambda: core.mic_enabled), daemon=True).start()
    if not args.headless and not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    try:
        uvicorn.run(build_app(), host=args.host, port=args.port, log_level="info")
    finally:
        core.worker.stop()
        core.backups.stop_scheduler()
        core.inference.stop_all()

if __name__ == "__main__":
    main()
