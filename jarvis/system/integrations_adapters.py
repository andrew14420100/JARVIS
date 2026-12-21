"""Adapter integrazioni reali JARVIS: health autenticata, errori, timeout, retry.

Regole di onestà (audit modulo B):
- ``operativa`` SOLO dopo una probe HTTP autenticata riuscita in questa istanza.
- ``configurata`` = credenziali presenti ma probe non ancora eseguita/riuscita.
- ``non-configurata`` = mancano variabili env richieste (solo NOMI, mai valori).
- ``bloccata`` = disabilitata dall'utente o probe impossibile dichiarata
  (es. Oracle: firma OCI richiede SDK/chiave RSA, stato solo dichiarato).
- ``errore`` = probe eseguita e fallita (HTTP/rete/timeout), dettaglio sanificato.

Nessun segreto viene mai restituito, loggato o incluso negli errori: i messaggi
passano da :func:`_sanitize` che rimuove eventuali valori env noti.
Trasporto HTTP iniettabile (``httpx.MockTransport`` nei test, server mock locale
via ``base_urls``), retry con backoff su 429/5xx ed errori di rete.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from email.message import EmailMessage
from typing import Any, Callable, Mapping
from urllib.parse import quote

import httpx

from .net import http_client

STATES = ("non-configurata", "configurata", "bloccata", "errore", "operativa")


def _sanitize(text: str, env: Mapping[str, str]) -> str:
    out = str(text)
    for value in env.values():
        if value and len(str(value)) >= 6:
            out = out.replace(str(value), "***")
    return out[:500]


class AdapterError(RuntimeError):
    def __init__(self, message: str, http_status: int | None = None):
        super().__init__(message)
        self.http_status = http_status


class BaseAdapter:
    """Base comune: env, client HTTP con timeout/retry, stato onesto."""

    name = "base"
    label = "Base"
    required_env: tuple[str, ...] = ()
    # alternative: basta una delle tuple (es. Discord webhook OPPURE bot token)
    required_any: tuple[tuple[str, ...], ...] = ()

    def __init__(self, env: Mapping[str, str] | None = None,
                 transport: httpx.BaseTransport | None = None,
                 base_url: str | None = None, timeout: float = 10.0,
                 retries: int = 2, sleep: Callable[[float], None] = time.sleep,
                 enabled: bool = True):
        self._env_override = env
        self.transport = transport
        self.base_url = (base_url or "").rstrip("/")
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self._sleep = sleep
        self.enabled = enabled
        self._last_probe: dict | None = None

    @property
    def env(self) -> Mapping[str, str]:
        return self._env_override if self._env_override is not None else os.environ

    def _get(self, key: str, default: str = "") -> str:
        return str(self.env.get(key) or default)

    def present_env(self) -> list[str]:
        keys = list(self.required_env) + [k for grp in self.required_any for k in grp]
        return [k for k in dict.fromkeys(keys) if self._get(k)]

    def missing_env(self) -> list[str]:
        missing = [k for k in self.required_env if not self._get(k)]
        if self.required_any and not any(all(self._get(k) for k in grp)
                                          for grp in self.required_any):
            missing += ["/".join(grp) for grp in self.required_any]
        return missing

    def configured(self) -> bool:
        return not self.missing_env()

    def _client(self) -> httpx.Client:
        if self.transport is not None:  # test/mock: niente proxy di sistema
            return httpx.Client(transport=self.transport, timeout=self.timeout,
                                trust_env=False)
        if "://127.0.0.1" in self.base_url or "://localhost" in self.base_url:
            # endpoint locale (mock/self-hosted): mai via proxy di sistema
            return httpx.Client(timeout=self.timeout, trust_env=False)
        return http_client(timeout=self.timeout)

    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        """Richiesta con retry su 429/5xx e rete; solleva AdapterError sanificato."""
        last_exc: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                with self._client() as client:
                    resp = client.request(method, url, **kwargs)
                if resp.status_code in (429,) or resp.status_code >= 500:
                    if attempt < self.retries:
                        self._sleep(min(2.0, 0.2 * (2 ** attempt)))
                        continue
                return resp
            except httpx.HTTPError as exc:  # timeout, DNS, connessione
                last_exc = exc
                if attempt < self.retries:
                    self._sleep(min(2.0, 0.2 * (2 ** attempt)))
                    continue
        raise AdapterError(_sanitize(f"Rete/timeout: {last_exc}", self.env))

    def _json_or_raise(self, resp: httpx.Response, what: str) -> Any:
        if resp.status_code >= 400:
            detail = ""
            try:
                data = resp.json()
                detail = str(data.get("message") or data.get("error") or
                             data.get("description") or "")[:200]
            except Exception:
                detail = resp.text[:200]
            raise AdapterError(
                _sanitize(f"{what}: HTTP {resp.status_code} {detail}".strip(), self.env),
                http_status=resp.status_code)
        try:
            return resp.json()
        except Exception:
            return {}

    # --- stato / health -------------------------------------------------
    def status(self) -> dict:
        """Stato senza probe: mai 'operativa' senza probe riuscita."""
        if not self.enabled:
            state, detail = "bloccata", "Disabilitata dall'utente."
        elif not self.configured():
            state = "non-configurata"
            detail = "Mancano credenziali: " + ", ".join(self.missing_env())
        elif self._last_probe and self._last_probe.get("ok"):
            state, detail = "operativa", self._last_probe.get("detail", "")
        elif self._last_probe:
            state, detail = "errore", self._last_probe.get("detail", "")
        else:
            state = "configurata"
            detail = "Credenziali presenti; probe autenticata non ancora eseguita."
        return {"name": self.name, "label": self.label, "state": state,
                "enabled": self.enabled, "detail": detail,
                "required_env": list(self.required_env) +
                ["/".join(g) for g in self.required_any],
                "present_env": self.present_env(),
                "missing_env": self.missing_env(),
                "last_probe": self._last_probe}

    def _probe(self) -> dict:
        """Implementata dalle sottoclassi: ritorna {detail, ...} o solleva."""
        raise NotImplementedError

    def health(self) -> dict:
        started = time.time()
        base = {"name": self.name, "label": self.label, "checked_at": started}
        if not self.enabled:
            result = {**base, "ok": False, "state": "bloccata",
                      "detail": "Disabilitata dall'utente."}
        elif not self.configured():
            result = {**base, "ok": False, "state": "non-configurata",
                      "detail": "Mancano credenziali: " + ", ".join(self.missing_env())}
        else:
            try:
                info = self._probe() or {}
                result = {**base, "ok": True, "state": "operativa",
                          "detail": info.pop("detail", "Probe autenticata riuscita."),
                          **info}
            except AdapterError as exc:
                result = {**base, "ok": False, "state": "errore",
                          "detail": _sanitize(str(exc), self.env),
                          "http_status": exc.http_status}
            except Exception as exc:  # mai propagare segreti/stack all'API
                result = {**base, "ok": False, "state": "errore",
                          "detail": _sanitize(f"{type(exc).__name__}: {exc}", self.env)}
        result["latency_ms"] = round((time.time() - started) * 1000)
        self._last_probe = {k: result[k] for k in
                            ("ok", "state", "detail", "checked_at", "latency_ms")
                            if k in result}
        return result

    def send(self, recipient: str, text: str, subject: str = "") -> dict:
        return {"ok": False, "channel": self.name,
                "error": f"Invio non supportato per {self.label}."}

    def _guard_send(self) -> dict | None:
        if not self.enabled:
            return {"ok": False, "channel": self.name, "state": "bloccata",
                    "error": f"{self.label} disabilitata."}
        if not self.configured():
            return {"ok": False, "channel": self.name, "state": "non-configurata",
                    "error": f"{self.label} non configurata: mancano " +
                             ", ".join(self.missing_env())}
        return None


class GitHubAdapter(BaseAdapter):
    name, label = "github", "GitHub"
    required_env = ("GITHUB_TOKEN",)

    def _headers(self) -> dict:
        h = {"Accept": "application/vnd.github+json", "User-Agent": "JARVIS"}
        if self._get("GITHUB_TOKEN"):
            h["Authorization"] = f"Bearer {self._get('GITHUB_TOKEN')}"
        return h

    def _api(self) -> str:
        return self.base_url or "https://api.github.com"

    def _probe(self) -> dict:
        resp = self.request("GET", f"{self._api()}/user", headers=self._headers())
        data = self._json_or_raise(resp, "GitHub /user")
        return {"detail": f"Autenticato come {data.get('login', '?')}.",
                "login": data.get("login")}

    def repo(self, owner: str, repo: str) -> dict:
        """Repo pubblico anche senza token; privato solo con token valido."""
        try:
            resp = self.request(
                "GET", f"{self._api()}/repos/{quote(owner)}/{quote(repo)}",
                headers=self._headers())
            d = self._json_or_raise(resp, "GitHub repo")
            return {"ok": True, "full_name": d.get("full_name"),
                    "default_branch": d.get("default_branch"),
                    "open_issues": d.get("open_issues_count"),
                    "updated_at": d.get("updated_at"), "private": d.get("private")}
        except AdapterError as exc:
            return {"ok": False, "error": _sanitize(str(exc), self.env)}


class TelegramAdapter(BaseAdapter):
    name, label = "telegram", "Telegram"
    required_env = ("TELEGRAM_BOT_TOKEN",)

    def _api(self) -> str:
        return self.base_url or f"https://api.telegram.org/bot{self._get('TELEGRAM_BOT_TOKEN')}"

    def _probe(self) -> dict:
        resp = self.request("GET", f"{self._api()}/getMe")
        data = self._json_or_raise(resp, "Telegram getMe")
        if not data.get("ok"):
            raise AdapterError("Telegram getMe: risposta ok=false")
        bot = (data.get("result") or {}).get("username", "?")
        return {"detail": f"Bot @{bot} raggiungibile.", "bot": bot}

    def send(self, recipient: str, text: str, subject: str = "") -> dict:
        guard = self._guard_send()
        if guard:
            return guard
        chat_id = recipient or self._get("TELEGRAM_CHAT_ID")
        if not chat_id:
            return {"ok": False, "channel": self.name, "state": "bloccata",
                    "error": "chat_id mancante (destinatario o TELEGRAM_CHAT_ID)."}
        body = f"{subject}\n{text}".strip() if subject else text
        try:
            resp = self.request("POST", f"{self._api()}/sendMessage",
                                json={"chat_id": chat_id, "text": body[:4096]})
            data = self._json_or_raise(resp, "Telegram sendMessage")
            if not data.get("ok"):
                raise AdapterError("Telegram sendMessage: ok=false")
            return {"ok": True, "channel": self.name,
                    "message_id": (data.get("result") or {}).get("message_id")}
        except AdapterError as exc:
            return {"ok": False, "channel": self.name,
                    "error": _sanitize(str(exc), self.env)}


class DiscordAdapter(BaseAdapter):
    name, label = "discord", "Discord"
    required_any = (("DISCORD_WEBHOOK_URL",), ("DISCORD_BOT_TOKEN",))

    def _probe(self) -> dict:
        webhook = self._get("DISCORD_WEBHOOK_URL")
        if webhook and not self.base_url:
            resp = self.request("GET", webhook)
            data = self._json_or_raise(resp, "Discord webhook")
            return {"detail": f"Webhook '{data.get('name', '?')}' valido.",
                    "webhook_name": data.get("name")}
        api = self.base_url or "https://discord.com/api/v10"
        if webhook:  # base_url di test: il webhook è servito dal mock locale
            resp = self.request("GET", f"{api}/webhook")
            data = self._json_or_raise(resp, "Discord webhook")
            return {"detail": f"Webhook '{data.get('name', '?')}' valido."}
        resp = self.request("GET", f"{api}/users/@me",
                            headers={"Authorization": f"Bot {self._get('DISCORD_BOT_TOKEN')}"})
        data = self._json_or_raise(resp, "Discord /users/@me")
        return {"detail": f"Bot {data.get('username', '?')} autenticato."}

    def send(self, recipient: str, text: str, subject: str = "") -> dict:
        guard = self._guard_send()
        if guard:
            return guard
        content = (f"**{subject}**\n{text}" if subject else text)[:2000]
        try:
            webhook = self._get("DISCORD_WEBHOOK_URL")
            if webhook and not self.base_url:
                resp = self.request("POST", webhook, json={"content": content})
            elif webhook:
                resp = self.request("POST", f"{self.base_url}/webhook",
                                    json={"content": content})
            else:
                channel = recipient or self._get("DISCORD_CHANNEL_ID")
                if not channel:
                    return {"ok": False, "channel": self.name, "state": "bloccata",
                            "error": "channel_id mancante (destinatario o DISCORD_CHANNEL_ID)."}
                api = self.base_url or "https://discord.com/api/v10"
                resp = self.request(
                    "POST", f"{api}/channels/{quote(str(channel))}/messages",
                    headers={"Authorization": f"Bot {self._get('DISCORD_BOT_TOKEN')}"},
                    json={"content": content})
            if resp.status_code >= 400:
                self._json_or_raise(resp, "Discord invio")
            return {"ok": True, "channel": self.name, "http_status": resp.status_code}
        except AdapterError as exc:
            return {"ok": False, "channel": self.name,
                    "error": _sanitize(str(exc), self.env)}


class CloudflareAdapter(BaseAdapter):
    name, label = "cloudflare", "Cloudflare"
    required_env = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")

    def _probe(self) -> dict:
        api = self.base_url or "https://api.cloudflare.com/client/v4"
        resp = self.request(
            "GET", f"{api}/accounts/{quote(self._get('CLOUDFLARE_ACCOUNT_ID'))}",
            headers={"Authorization": f"Bearer {self._get('CLOUDFLARE_API_TOKEN')}"})
        data = self._json_or_raise(resp, "Cloudflare account")
        if data.get("success") is False:
            raise AdapterError("Cloudflare: success=false")
        account = (data.get("result") or {}).get("name", "?")
        return {"detail": f"Account '{account}' raggiungibile.", "account": account}


class GoogleAuth:
    """Refresh token OAuth Google condiviso da Gmail/Calendar/Drive.

    Credenziali solo da env: GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET,
    GOOGLE_OAUTH_REFRESH_TOKEN. Access token in memoria con scadenza, mai salvato.
    """

    REQUIRED = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET",
                "GOOGLE_OAUTH_REFRESH_TOKEN")

    def __init__(self, owner: BaseAdapter):
        self.owner = owner
        self._token = ""
        self._expires_at = 0.0

    def access_token(self) -> str:
        if self._token and time.time() < self._expires_at - 30:
            return self._token
        o = self.owner
        url = (f"{o.base_url}/token" if o.base_url
               else "https://oauth2.googleapis.com/token")
        resp = o.request("POST", url, data={
            "client_id": o._get("GOOGLE_OAUTH_CLIENT_ID"),
            "client_secret": o._get("GOOGLE_OAUTH_CLIENT_SECRET"),
            "refresh_token": o._get("GOOGLE_OAUTH_REFRESH_TOKEN"),
            "grant_type": "refresh_token"})
        data = o._json_or_raise(resp, "Google OAuth refresh")
        token = data.get("access_token") or ""
        if not token:
            raise AdapterError("Google OAuth: access_token assente nella risposta.")
        self._token = token
        self._expires_at = time.time() + float(data.get("expires_in") or 3600)
        return token

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.access_token()}"}


class _GoogleAdapter(BaseAdapter):
    required_env = GoogleAuth.REQUIRED

    def __init__(self, *args, auth: GoogleAuth | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.auth = auth or GoogleAuth(self)

    def _api(self, default: str) -> str:
        return self.base_url or default


class GmailAdapter(_GoogleAdapter):
    name, label = "gmail", "Gmail"

    def _probe(self) -> dict:
        resp = self.request(
            "GET", f"{self._api('https://gmail.googleapis.com')}/gmail/v1/users/me/profile",
            headers=self.auth.headers())
        data = self._json_or_raise(resp, "Gmail profile")
        return {"detail": f"Casella {data.get('emailAddress', '?')} raggiungibile.",
                "email": data.get("emailAddress"),
                "messages_total": data.get("messagesTotal")}

    def send(self, recipient: str, text: str, subject: str = "") -> dict:
        guard = self._guard_send()
        if guard:
            return guard
        if not recipient:
            return {"ok": False, "channel": self.name, "state": "bloccata",
                    "error": "Destinatario email mancante."}
        msg = EmailMessage()
        msg["To"] = recipient
        msg["Subject"] = subject or "Messaggio JARVIS"
        msg.set_content(text)
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        try:
            resp = self.request(
                "POST",
                f"{self._api('https://gmail.googleapis.com')}/gmail/v1/users/me/messages/send",
                headers=self.auth.headers(), json={"raw": raw})
            data = self._json_or_raise(resp, "Gmail send")
            return {"ok": True, "channel": self.name, "message_id": data.get("id")}
        except AdapterError as exc:
            return {"ok": False, "channel": self.name,
                    "error": _sanitize(str(exc), self.env)}


class GoogleCalendarAdapter(_GoogleAdapter):
    name, label = "google-calendar", "Google Calendar"

    def _probe(self) -> dict:
        resp = self.request(
            "GET", f"{self._api('https://www.googleapis.com')}/calendar/v3/users/me/calendarList",
            headers=self.auth.headers(), params={"maxResults": 1})
        data = self._json_or_raise(resp, "Google Calendar list")
        items = data.get("items") or []
        return {"detail": f"{len(items)} calendari visibili (probe).",
                "calendars_visible": len(items)}

    def upcoming(self, max_results: int = 10) -> dict:
        guard = self._guard_send()
        if guard:
            return guard
        try:
            resp = self.request(
                "GET",
                f"{self._api('https://www.googleapis.com')}/calendar/v3/calendars/primary/events",
                headers=self.auth.headers(),
                params={"maxResults": max_results, "singleEvents": "true",
                        "orderBy": "startTime",
                        "timeMin": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
            data = self._json_or_raise(resp, "Google Calendar events")
            events = [{"summary": e.get("summary", ""),
                       "start": (e.get("start") or {}).get("dateTime") or
                                (e.get("start") or {}).get("date", "")}
                      for e in data.get("items") or []]
            return {"ok": True, "events": events}
        except AdapterError as exc:
            return {"ok": False, "error": _sanitize(str(exc), self.env)}


class GoogleDriveAdapter(_GoogleAdapter):
    name, label = "google-drive", "Google Drive"

    def _probe(self) -> dict:
        resp = self.request(
            "GET", f"{self._api('https://www.googleapis.com')}/drive/v3/about",
            headers=self.auth.headers(), params={"fields": "user,storageQuota"})
        data = self._json_or_raise(resp, "Google Drive about")
        user = (data.get("user") or {}).get("emailAddress", "?")
        return {"detail": f"Drive di {user} raggiungibile.", "email": user}

    def list_files(self, max_results: int = 10) -> dict:
        guard = self._guard_send()
        if guard:
            return guard
        try:
            resp = self.request(
                "GET", f"{self._api('https://www.googleapis.com')}/drive/v3/files",
                headers=self.auth.headers(),
                params={"pageSize": max_results, "fields": "files(id,name,mimeType,modifiedTime)"})
            data = self._json_or_raise(resp, "Google Drive files")
            return {"ok": True, "files": data.get("files") or []}
        except AdapterError as exc:
            return {"ok": False, "error": _sanitize(str(exc), self.env)}


class WhatsAppAdapter(BaseAdapter):
    """WhatsApp Cloud API ufficiale Meta (Graph), niente automazioni non ufficiali."""

    name, label = "whatsapp", "WhatsApp Cloud (ufficiale)"
    required_env = ("WHATSAPP_ACCESS_TOKEN", "WHATSAPP_PHONE_NUMBER_ID")

    def _api(self) -> str:
        version = self._get("WHATSAPP_API_VERSION", "v21.0")
        return self.base_url or f"https://graph.facebook.com/{version}"

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._get('WHATSAPP_ACCESS_TOKEN')}"}

    def _probe(self) -> dict:
        pid = quote(self._get("WHATSAPP_PHONE_NUMBER_ID"))
        resp = self.request("GET", f"{self._api()}/{pid}",
                            headers=self._headers(),
                            params={"fields": "display_phone_number,verified_name"})
        data = self._json_or_raise(resp, "WhatsApp phone number")
        return {"detail": f"Numero {data.get('display_phone_number', '?')} "
                          f"({data.get('verified_name', '?')}) raggiungibile."}

    def send(self, recipient: str, text: str, subject: str = "") -> dict:
        guard = self._guard_send()
        if guard:
            return guard
        if not recipient:
            return {"ok": False, "channel": self.name, "state": "bloccata",
                    "error": "Numero destinatario mancante (formato internazionale)."}
        body = f"{subject}\n{text}".strip() if subject else text
        pid = quote(self._get("WHATSAPP_PHONE_NUMBER_ID"))
        try:
            resp = self.request(
                "POST", f"{self._api()}/{pid}/messages", headers=self._headers(),
                json={"messaging_product": "whatsapp", "to": recipient,
                      "type": "text", "text": {"body": body[:4096]}})
            data = self._json_or_raise(resp, "WhatsApp send")
            messages = data.get("messages") or [{}]
            return {"ok": True, "channel": self.name,
                    "message_id": messages[0].get("id")}
        except AdapterError as exc:
            return {"ok": False, "channel": self.name,
                    "error": _sanitize(str(exc), self.env)}


class AwsAdapter(BaseAdapter):
    """Health AWS reale: STS GetCallerIdentity firmato SigV4 (solo stdlib)."""

    name, label = "aws", "AWS"
    required_env = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")

    def _probe(self) -> dict:
        region = self._get("AWS_REGION") or self._get("AWS_DEFAULT_REGION") or "us-east-1"
        host = f"sts.{region}.amazonaws.com"
        url = f"{self.base_url}/" if self.base_url else f"https://{host}/"
        payload = "Action=GetCallerIdentity&Version=2011-06-15"
        now = time.gmtime()
        amz_date = time.strftime("%Y%m%dT%H%M%SZ", now)
        date_stamp = time.strftime("%Y%m%d", now)
        headers = {"content-type": "application/x-www-form-urlencoded",
                   "host": host, "x-amz-date": amz_date}
        if self._get("AWS_SESSION_TOKEN"):
            headers["x-amz-security-token"] = self._get("AWS_SESSION_TOKEN")
        signed = ";".join(sorted(headers))
        canonical = "\n".join(
            ["POST", "/", "",
             "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)),
             signed, hashlib.sha256(payload.encode()).hexdigest()])
        scope = f"{date_stamp}/{region}/sts/aws4_request"
        to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                             hashlib.sha256(canonical.encode()).hexdigest()])

        def _hmac(key: bytes, msg: str) -> bytes:
            return hmac.new(key, msg.encode(), hashlib.sha256).digest()

        k = _hmac(("AWS4" + self._get("AWS_SECRET_ACCESS_KEY")).encode(), date_stamp)
        k = _hmac(k, region); k = _hmac(k, "sts"); k = _hmac(k, "aws4_request")
        signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
        headers["Authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self._get('AWS_ACCESS_KEY_ID')}/{scope}, "
            f"SignedHeaders={signed}, Signature={signature}")
        resp = self.request("POST", url, headers=headers, content=payload)
        if resp.status_code >= 400:
            raise AdapterError(f"AWS STS: HTTP {resp.status_code} "
                               f"{resp.text[:200]}", http_status=resp.status_code)
        account = ""
        for tag in ("Account", "Arn"):
            marker = f"<{tag}>"
            if marker in resp.text:
                account = resp.text.split(marker, 1)[1].split("<", 1)[0]
                if tag == "Account":
                    break
        return {"detail": f"STS GetCallerIdentity ok (account {account or '?'}).",
                "account": account, "region": region}


class OracleAdapter(BaseAdapter):
    """Oracle Cloud: stato DICHIARATO, nessuna probe finta.

    La firma OCI richiede chiave RSA/SDK non presenti nelle dipendenze: se la
    configurazione è presente lo dichiariamo, ma 'operativa' non viene mai
    affermata senza verifica.
    """

    name, label = "oracle", "Oracle Cloud (dichiarato)"
    required_any = (("OCI_CONFIG_FILE",), ("OCI_TENANCY_OCID", "OCI_USER_OCID"))

    def _probe(self) -> dict:
        raise AdapterError(
            "Probe OCI non eseguibile: firma RSA/SDK assenti. "
            "Stato dichiarato da configurazione, non verificato.")

    def health(self) -> dict:
        result = super().health()
        if result["state"] == "errore" and self.configured():
            result["state"] = "bloccata"  # dichiarata, non un errore del servizio
            self._last_probe = {**result, "ok": False}
            self._last_probe = {k: self._last_probe[k] for k in
                                ("ok", "state", "detail", "checked_at", "latency_ms")
                                if k in self._last_probe}
        return result


ADAPTER_CLASSES: dict[str, type[BaseAdapter]] = {
    cls.name: cls for cls in (GitHubAdapter, TelegramAdapter, DiscordAdapter,
                              CloudflareAdapter, GmailAdapter, GoogleCalendarAdapter,
                              GoogleDriveAdapter, WhatsAppAdapter, AwsAdapter,
                              OracleAdapter)
}
SEND_CHANNELS = ("telegram", "discord", "whatsapp", "gmail")


class AdapterRegistry:
    """Registro adapter: status onesto, health on-demand, invio per canale.

    ``enabled_fn(name)->bool`` collega gli interruttori on/off esistenti
    (settings ``integration.<name>``) senza duplicare lo stato.
    """

    def __init__(self, env: Mapping[str, str] | None = None,
                 transport: httpx.BaseTransport | None = None,
                 base_urls: Mapping[str, str] | None = None,
                 timeout: float = 10.0, retries: int = 2,
                 sleep: Callable[[float], None] = time.sleep,
                 enabled_fn: Callable[[str], bool] | None = None):
        self.enabled_fn = enabled_fn
        base_urls = base_urls or {}
        kwargs = dict(env=env, transport=transport, timeout=timeout,
                      retries=retries, sleep=sleep)
        # Google: un solo refresh condiviso tra Gmail/Calendar/Drive
        gmail = GmailAdapter(base_url=base_urls.get("gmail"), **kwargs)
        self.adapters: dict[str, BaseAdapter] = {"gmail": gmail}
        for name in ("google-calendar", "google-drive"):
            self.adapters[name] = ADAPTER_CLASSES[name](
                base_url=base_urls.get(name), auth=gmail.auth, **kwargs)
        for name, cls in ADAPTER_CLASSES.items():
            if name not in self.adapters:
                self.adapters[name] = cls(base_url=base_urls.get(name), **kwargs)

    def get(self, name: str) -> BaseAdapter:
        if name not in self.adapters:
            raise ValueError(f"Integrazione sconosciuta: {name}")
        adapter = self.adapters[name]
        if self.enabled_fn is not None:
            adapter.enabled = bool(self.enabled_fn(name))
        return adapter

    def names(self) -> list[str]:
        return list(self.adapters)

    def status(self, probe: bool = False) -> list[dict]:
        out = []
        for name in self.adapters:
            adapter = self.get(name)
            out.append(adapter.health() if probe else adapter.status())
        return out

    def health(self, name: str) -> dict:
        return self.get(name).health()

    def health_all(self) -> list[dict]:
        return self.status(probe=True)

    def send(self, channel: str, recipient: str, text: str,
             subject: str = "") -> dict:
        if channel not in self.adapters:
            return {"ok": False, "channel": channel, "state": "bloccata",
                    "error": f"Canale sconosciuto: {channel}. "
                             f"Disponibili: {', '.join(SEND_CHANNELS)}"}
        return self.get(channel).send(recipient, text, subject)
