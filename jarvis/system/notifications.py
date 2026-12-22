"""Notifiche configurabili: webhook, email SMTP, push web (chiavi VAPID da env).

Esiti distinti: `completed` solo per lavoro finito, `awaiting_confirmation`
per approvazioni (mai completate), dedupe persistente via ProactiveEngine.
"""
from __future__ import annotations
import os, smtplib
from email.message import EmailMessage
import httpx
from .net import http_client

class Notifications:
    def __init__(self, proactive, adapters=None):
        self.proactive = proactive
        self.adapters = adapters  # AdapterRegistry opzionale (telegram/discord/...)
    def attach_adapters(self, adapters) -> None:
        self.adapters = adapters
    def status(self) -> dict:
        proactive_status = {}
        fn = getattr(self.proactive, "status", None)
        if callable(fn):
            try:
                proactive_status = fn()
            except Exception:
                proactive_status = {}
        return {"proactive": proactive_status,"webhook_configured": bool(os.environ.get("JARVIS_NOTIFY_WEBHOOK_URL")),
                "email_configured": bool(os.environ.get("JARVIS_SMTP_HOST") and os.environ.get("JARVIS_NOTIFY_EMAIL")),
                "web_push_configured": bool(os.environ.get("JARVIS_VAPID_PUBLIC_KEY")),
                "adapter_channels": ({a["name"]: a["state"] for a in self.adapters.status()
                                      if a["name"] in ("telegram", "discord",
                                                       "whatsapp", "gmail")}
                                     if self.adapters is not None else {}),
                "note": "Canali attivi solo se configurati da Andrea sul server; segreti fuori repo. "
                        "Stato adapter senza probe: 'operativa' solo dopo health riuscita."}
    def notify_work_done(self, title: str, detail: str = "", ok: bool = True,
                         channels: list[str] | None = None) -> dict:
        out = self.send(f"{'Lavoro completato' if ok else 'Lavoro fallito'}: {title}",
                        detail or "Fatto, signore.", 2 if ok else 4,
                        channels=channels, kind="work_done" if ok else "work_failed",
                        dedupe_key=f"work-done:{title}", cooldown_seconds=60)
        out["status"] = "completed" if ok else "failed"
        out["completed"] = bool(ok)
        out["awaiting_confirmation"] = False
        return out
    def notify_approval_needed(self, title: str, detail: str = "",
                               channels: list[str] | None = None,
                               action: dict | None = None) -> dict:
        out = self.send(f"Approvazione richiesta: {title}",
                        detail or "In attesa della sua decisione, signore.", 3,
                        channels=channels, kind="approval",
                        requires_approval=True, action=action,
                        dedupe_key=f"approval:{title}", cooldown_seconds=300)
        out["status"] = "awaiting_confirmation"
        out["completed"] = False
        out["awaiting_confirmation"] = True
        return out
    def history(self, limit: int = 50, status: str | None = None) -> list[dict]:
        """Storia notifiche persistente (via ProactiveEngine)."""
        fn = getattr(self.proactive, "list_notices", None)
        if not callable(fn):
            return []
        try:
            return fn(limit=limit, status=status)
        except TypeError:
            return fn(limit)
    def send(self, title: str, body: str, priority: int = 2,
             channels: list[str] | None = None,
             recipients: dict | None = None, kind: str = "info",
             requires_approval: bool = False, action: dict | None = None,
             dedupe_key: str | None = None,
             cooldown_seconds: float = 0) -> dict:
        try:
            notice = self.proactive.notify(
                title, body, priority, key=dedupe_key,
                cooldown_seconds=cooldown_seconds, kind=kind,
                requires_approval=requires_approval, action=action)
        except TypeError:  # proactive minimale (fake): firma storica
            notice = self.proactive.notify(title, body, priority)
        delivered = {"in_app": notice["delivered"]}
        url = os.environ.get("JARVIS_NOTIFY_WEBHOOK_URL","")
        if url:
            last_exc = None
            for _attempt in range(2):  # un retry su rete/5xx
                try:
                    with http_client(timeout=15) as c:
                        r = c.post(url, json={"title": title, "body": body, "priority": priority})
                    delivered["webhook"] = r.status_code < 300
                    if delivered["webhook"] or r.status_code < 500:
                        break
                except Exception as exc:
                    last_exc = exc; delivered["webhook"] = False
            if last_exc is not None and not delivered.get("webhook"):
                delivered["webhook_error"] = str(last_exc)
        host, to = os.environ.get("JARVIS_SMTP_HOST",""), os.environ.get("JARVIS_NOTIFY_EMAIL","")
        if host and to:
            try:
                msg = EmailMessage(); msg["Subject"] = title; msg["To"] = to
                msg["From"] = os.environ.get("JARVIS_SMTP_FROM", to); msg.set_content(body)
                with smtplib.SMTP(host, int(os.environ.get("JARVIS_SMTP_PORT","587")), timeout=20) as s:
                    s.starttls()
                    if os.environ.get("JARVIS_SMTP_USER"):
                        s.login(os.environ["JARVIS_SMTP_USER"], os.environ.get("JARVIS_SMTP_PASSWORD",""))
                    s.send_message(msg)
                delivered["email"] = True
            except Exception as exc: delivered["email"] = False; delivered["email_error"] = str(exc)
        # Canali adapter (telegram/discord/whatsapp/gmail): solo se richiesti
        # esplicitamente o se JARVIS_NOTIFY_CHANNELS li dichiara; esito onesto.
        wanted = channels
        if wanted is None:
            wanted = [c.strip() for c in
                      os.environ.get("JARVIS_NOTIFY_CHANNELS", "").split(",") if c.strip()]
        for channel in wanted or []:
            if self.adapters is None:
                delivered[channel] = False
                delivered[f"{channel}_error"] = "Adapter non collegati a Notifications."
                continue
            outcome = self.adapters.send(channel, (recipients or {}).get(channel, ""),
                                         body, subject=title)
            delivered[channel] = bool(outcome.get("ok"))
            if not outcome.get("ok"):
                delivered[f"{channel}_error"] = outcome.get("error", "")
                delivered[f"{channel}_state"] = outcome.get("state", "errore")
        any_delivered = any(v is True for v in delivered.values())
        return {"ok": True, "notice": notice, "delivered": delivered,
                "any_delivered": any_delivered,
                "deduplicated": bool(notice.get("suppressed")),
                "status": ("awaiting_confirmation" if requires_approval
                           else notice.get("status", "delivered")),
                "completed": False if requires_approval else None,
                "awaiting_confirmation": bool(requires_approval)}
