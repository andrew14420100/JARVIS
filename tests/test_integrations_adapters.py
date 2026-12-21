"""Adapter integrazioni (modulo B): health autenticata, stati onesti,
retry/timeout, errori sanificati. Mock HTTP dichiarati (httpx.MockTransport
e server locale) + GitHub pubblico reale se la rete risponde."""
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from jarvis.system.integrations_adapters import AdapterRegistry

SECRET = "segreto-di-prova-123456"
FULL_ENV = {
    "GITHUB_TOKEN": SECRET, "TELEGRAM_BOT_TOKEN": SECRET,
    "DISCORD_WEBHOOK_URL": f"https://discord.example/api/webhooks/1/{SECRET}",
    "CLOUDFLARE_API_TOKEN": SECRET, "CLOUDFLARE_ACCOUNT_ID": "acc1",
    "GOOGLE_OAUTH_CLIENT_ID": "cid", "GOOGLE_OAUTH_CLIENT_SECRET": SECRET,
    "GOOGLE_OAUTH_REFRESH_TOKEN": SECRET,
    "WHATSAPP_ACCESS_TOKEN": SECRET, "WHATSAPP_PHONE_NUMBER_ID": "12345",
    "AWS_ACCESS_KEY_ID": "AKIAEXAMPLE", "AWS_SECRET_ACCESS_KEY": SECRET,
    "OCI_CONFIG_FILE": "/tmp/oci/config",
}


def router(routes, calls=None):
    """routes: {(method, path_suffix): (status, json)} oppure callable."""
    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append((request.method, str(request.url),
                          dict(request.headers), request.content))
        for (method, suffix), outcome in routes.items():
            if request.method == method and request.url.path.endswith(suffix):
                if callable(outcome):
                    return outcome(request)
                status, payload = outcome
                if isinstance(payload, str):
                    return httpx.Response(status, text=payload)
                return httpx.Response(status, json=payload)
        return httpx.Response(404, json={"message": "not found"})
    return httpx.MockTransport(handler)


def registry(routes, env=None, calls=None, **kw):
    return AdapterRegistry(env=FULL_ENV if env is None else env,
                           transport=router(routes, calls),
                           sleep=lambda s: None, **kw)


HAPPY = {
    ("GET", "/user"): (200, {"login": "andrea"}),
    ("GET", "/getMe"): (200, {"ok": True, "result": {"username": "jarvis_bot"}}),
    ("GET", "/webhooks/1/" + SECRET): (200, {"name": "jarvis-hook"}),
    ("GET", "/accounts/acc1"): (200, {"success": True, "result": {"name": "Andrea CF"}}),
    ("POST", "/token"): (200, {"access_token": "ya29.fake", "expires_in": 3600}),
    ("GET", "/gmail/v1/users/me/profile"): (200, {"emailAddress": "a@example.it",
                                                   "messagesTotal": 42}),
    ("GET", "/calendar/v3/users/me/calendarList"): (200, {"items": [{"id": "primary"}]}),
    ("GET", "/drive/v3/about"): (200, {"user": {"emailAddress": "a@example.it"}}),
    ("GET", "/12345"): (200, {"display_phone_number": "+39 06 000",
                              "verified_name": "JARVIS"}),
    ("POST", "/"): (200, "<GetCallerIdentityResponse><Account>123456789012</Account>"
                         "</GetCallerIdentityResponse>"),
}


def test_states_honest_before_and_after_probe():
    reg = registry(HAPPY, env={})
    assert all(a["state"] == "non-configurata" for a in reg.status())
    assert reg.health("telegram")["state"] == "non-configurata"
    reg = registry(HAPPY)
    before = {a["name"]: a["state"] for a in reg.status()}
    assert before["github"] == "configurata"  # mai operativa senza probe
    health = reg.health("github")
    assert health["ok"] and health["state"] == "operativa" and health["login"] == "andrea"
    after = {a["name"]: a["state"] for a in reg.status()}
    assert after["github"] == "operativa" and after["telegram"] == "configurata"
    assert SECRET not in json.dumps(reg.status()) + json.dumps(health)


def test_all_adapters_health_happy_path():
    reg = registry(HAPPY)
    results = {r["name"]: r for r in reg.health_all()}
    for name in ("github", "telegram", "discord", "cloudflare", "gmail",
                 "google-calendar", "google-drive", "whatsapp", "aws"):
        assert results[name]["state"] == "operativa", results[name]
    # Oracle: dichiarato, mai operativo senza verifica reale
    assert results["oracle"]["state"] == "bloccata"
    assert "dichiarato" in results["oracle"]["detail"]


def test_error_state_sanitized_and_disabled_blocked():
    routes = {("GET", "/user"): (401, {"message": f"Bad credentials {SECRET}"})}
    reg = registry(routes)
    health = reg.health("github")
    assert health["state"] == "errore" and health["http_status"] == 401
    assert SECRET not in health["detail"] and "***" in health["detail"]
    reg2 = AdapterRegistry(env=FULL_ENV, transport=router(HAPPY),
                           enabled_fn=lambda name: name != "telegram",
                           sleep=lambda s: None)
    assert reg2.health("telegram")["state"] == "bloccata"
    assert reg2.send("telegram", "1", "ciao")["state"] == "bloccata"


def test_retry_on_500_and_timeout():
    attempts = {"n": 0}
    def flaky(request):
        attempts["n"] += 1
        if attempts["n"] < 3:
            return httpx.Response(503, json={"message": "busy"})
        return httpx.Response(200, json={"login": "andrea"})
    reg = registry({("GET", "/user"): flaky})
    assert reg.health("github")["state"] == "operativa" and attempts["n"] == 3

    def timeout(request):
        raise httpx.ConnectTimeout("troppo lento", request=request)
    reg = registry({("GET", "/getMe"): timeout}, retries=1)
    health = reg.health("telegram")
    assert health["state"] == "errore" and "timeout" in health["detail"].lower()


def test_sends_telegram_discord_whatsapp_gmail():
    calls = []
    routes = dict(HAPPY)
    routes.update({
        ("POST", "/sendMessage"): (200, {"ok": True, "result": {"message_id": 9}}),
        ("POST", "/webhooks/1/" + SECRET): (204, ""),
        ("POST", "/12345/messages"): (200, {"messages": [{"id": "wamid.1"}]}),
        ("POST", "/gmail/v1/users/me/messages/send"): (200, {"id": "msg1"}),
    })
    reg = registry(routes, calls=calls)
    assert reg.send("telegram", "42", "Ciao", subject="Saluti")["message_id"] == 9
    assert reg.send("discord", "", "Ciao")["ok"]
    assert reg.send("whatsapp", "+393331234567", "Ciao")["message_id"] == "wamid.1"
    assert reg.send("gmail", "a@example.it", "Corpo", subject="Oggetto")["message_id"] == "msg1"
    gmail_call = next(c for c in calls if "messages/send" in c[1])
    raw = json.loads(gmail_call[3])["raw"]
    decoded = base64.urlsafe_b64decode(raw).decode()
    assert "Oggetto" in decoded and "Corpo" in decoded
    assert reg.send("canale-inesistente", "x", "y")["state"] == "bloccata"
    # senza credenziali: bloccata onesta, nessun invio finto
    empty = AdapterRegistry(env={}, transport=router(routes), sleep=lambda s: None)
    assert empty.send("telegram", "1", "ciao")["state"] == "non-configurata"


def test_google_refresh_shared_once_and_aws_sigv4():
    calls = []
    reg = registry(HAPPY, calls=calls)
    reg.health("gmail"); reg.health("google-calendar"); reg.health("google-drive")
    token_calls = [c for c in calls if c[1].endswith("/token")]
    assert len(token_calls) == 1  # un solo refresh condiviso
    reg.health("aws")
    aws_call = next(c for c in calls if "sts." in c[1])
    auth = aws_call[2].get("authorization", "")
    assert auth.startswith("AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE/")
    assert "SignedHeaders=" in auth and SECRET not in auth


def test_local_mock_http_server_real_socket():
    """Server HTTP locale vero (non MockTransport): GitHub via base_url."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"login": "locale", "full_name": "locale/repo",
                               "default_branch": "main", "open_issues_count": 0,
                               "updated_at": "2026-12-22", "private": False}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *args):
            pass
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        reg = AdapterRegistry(env=FULL_ENV, sleep=lambda s: None,
                              base_urls={"github": f"http://127.0.0.1:{server.server_port}"})
        health = reg.health("github")
        assert health["state"] == "operativa" and health["login"] == "locale"
        assert reg.get("github").repo("locale", "repo")["ok"]
    finally:
        server.shutdown()


def test_github_public_real_if_network():
    """GitHub pubblico reale (nessun token): skip onesto se la rete manca."""
    reg = AdapterRegistry(env={}, timeout=8, retries=0)
    out = reg.get("github").repo("octocat", "Hello-World")
    if not out.get("ok"):
        pytest.skip(f"Rete/GitHub non raggiungibile in questo ambiente: {out.get('error')}")
    assert out["full_name"] == "octocat/Hello-World"
