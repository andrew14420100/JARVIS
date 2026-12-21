"""Client HTTP robusto: proxy da env senza farsi rompere da NO_PROXY malformati.

Alcuni ambienti impostano NO_PROXY con voci IPv6 tra parentesi quadre che
httpx non sa parsare (``Invalid port: ':1]'``), bloccando ogni chiamata
esterna. Qui leggiamo solo il proxy esplicito e disattiviamo trust_env.
"""
from __future__ import annotations

import os
from pathlib import Path

import httpx


def http_client(**kwargs) -> httpx.Client:
    proxy = (os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
             or os.environ.get("http_proxy") or os.environ.get("HTTP_PROXY") or None)
    kwargs.setdefault("trust_env", False)
    system_ca = Path("/etc/ssl/certs/ca-certificates.crt")
    if system_ca.is_file():
        kwargs.setdefault("verify", str(system_ca))
    if proxy:
        kwargs.setdefault("proxy", proxy)
    return httpx.Client(**kwargs)
