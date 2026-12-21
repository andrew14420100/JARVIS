"""Vision Engine: screenshot solo autorizzato, indicatore, analisi via modello vision locale."""
from __future__ import annotations
import base64, importlib.util, io, platform, time
from typing import Any
from .security import Permission, SecurityEngine

class VisionEngine:
    def __init__(self, security: SecurityEngine, router):
        self.security, self.router = security, router
        self.capture_active = False; self.last_capture_at: float | None = None
    def status(self) -> dict[str, Any]:
        return {"capture_active": self.capture_active, "last_capture_at": self.last_capture_at,
                "pillow_installed": importlib.util.find_spec("PIL") is not None,
                "platform": platform.system(),
                "policy": "Nessuna acquisizione senza autorizzazione; mai password/contenuti sensibili."}
    def capture(self, confirmation_token: str = "", max_width: int = 1600) -> dict:
        ok, why = self.security.authorize("screen_capture", Permission.SCREEN, confirmation_token)
        if not ok: return {"ok": False, "error": why, "needs_confirmation": True}
        try:
            from PIL import ImageGrab  # type: ignore
        except Exception:
            return {"ok": False, "error": "Pillow/ImageGrab non disponibile su questa macchina: screenshot non eseguito."}
        self.capture_active = True
        try:
            img = ImageGrab.grab()
            if img.width > max_width: img = img.resize((max_width, int(img.height*max_width/img.width)))
            buf = io.BytesIO(); img.convert("RGB").save(buf, format="JPEG", quality=80)
            self.last_capture_at = time.time()
            self.security.audit("screen_capture", "ok", {"width": img.width, "height": img.height})
            return {"ok": True, "width": img.width, "height": img.height,
                    "jpeg_base64": base64.b64encode(buf.getvalue()).decode()}
        except Exception as exc:
            return {"ok": False, "error": f"Acquisizione fallita: {exc}"}
        finally:
            self.capture_active = False
    def analyze(self, question: str, confirmation_token: str = "") -> dict:
        shot = self.capture(confirmation_token)
        if not shot.get("ok"): return shot
        decision = self.router.route(question, has_image=True)
        if not decision.model:
            return {"ok": False, "error": "Nessun modello vision locale installato (sezione Modelli: Qwen2.5 VL), signore.",
                    "decision": decision.as_dict()}
        messages = [{"role": "user", "content": [
            {"type": "text", "text": question + " Non trascrivere password o dati sensibili visibili."},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{shot['jpeg_base64']}"}}]}]
        out = self.router.chat(messages, text_for_route=question, has_image=True)
        return {**out, "capture": {"width": shot["width"], "height": shot["height"]}}
