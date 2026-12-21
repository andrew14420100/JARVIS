"""Notifiche configurabili: webhook, email SMTP, push web (chiavi VAPID da env)."""
from __future__ import annotations
import os, smtplib
from email.message import EmailMessage
import httpx
from .net import http_client

class Notifications:
    def __init__(self, proactive):
        self.proactive = proactive
    def status(self) -> dict:
        return {"webhook_configured": bool(os.environ.get("JARVIS_NOTIFY_WEBHOOK_URL")),
                "email_configured": bool(os.environ.get("JARVIS_SMTP_HOST") and os.environ.get("JARVIS_NOTIFY_EMAIL")),
                "web_push_configured": bool(os.environ.get("JARVIS_VAPID_PUBLIC_KEY")),
                "note": "Canali attivi solo se configurati da Andrea sul server; segreti fuori repo."}
    def send(self, title: str, body: str, priority: int = 2) -> dict:
        notice = self.proactive.notify(title, body, priority)
        delivered = {"in_app": notice["delivered"]}
        url = os.environ.get("JARVIS_NOTIFY_WEBHOOK_URL","")
        if url:
            try:
                with http_client(timeout=15) as c:
                    r = c.post(url, json={"title": title, "body": body, "priority": priority})
                    delivered["webhook"] = r.status_code < 300
            except Exception as exc: delivered["webhook"] = False; delivered["webhook_error"] = str(exc)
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
        return {"ok": True, "notice": notice, "delivered": delivered}
