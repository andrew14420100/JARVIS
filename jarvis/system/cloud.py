"""Provider Router cloud multi-sorgente con rotazione quote, cooldown e fallback onesto.

Cervello primario: cloud 24/7, gratuito. Strategia: rotazione tra provider free
configurabili via env (mai segreti nel repo). Se un provider esaurisce la quota
(429/402/403) entra in cooldown persistito su SQLite e il router passa al
successivo nella catena del compito, fino al fallback llama.cpp locale
(server cloud CPU o client PC). Se anche il locale non è disponibile, errore
onesto con ``queue_suggested=True``: il chiamante può accodare il compito.

Ordine di priorità privacy: prima i provider che dichiarano di non trattenere/
usare i dati per addestramento (Groq, Cloudflare), poi gli altri; Gemini
free-tier è ultimo e OPZIONALE, disattivato di default (vedi nota in
``build_default_providers`` e docs/PROVIDERS.md).

Nessuna GPU cloud gratuita illimitata viene promessa: quote tracciate e dichiarate.
LiteLLM è stato valutato e NON adottato come dipendenza: motivazione in
docs/PROVIDERS.md; qui c'è l'equivalente leggero (router + cooldown + budget).
"""
from __future__ import annotations

import hashlib
import inspect
import json
import math
import os
import queue
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import asdict, dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx
from .latency_router import Candidate, parse_sse_delta, plan_attempts, profile_for
from .net import http_client

# Status HTTP che indicano quota/crediti esauriti o accesso free revocato:
# scatta il circuit breaker (cooldown) e la rotazione al provider successivo.
QUOTA_STATUS_CODES = {429, 402, 403}
# Cooldown di default (secondi) se il provider non manda Retry-After.
# 429 = rate limit temporaneo; 402/403 = quota/crediti finiti, di solito reset giornaliero.
DEFAULT_COOLDOWN_SECONDS = {429: 900, 402: 86_400, 403: 86_400}
BUDGET_WARNING_RATIO = 0.8  # avviso nello status all'80% del budget giornaliero
# Tetti giornalieri prudenti (richieste) sotto le quote free verificate dic 2026.
DEFAULT_DAILY_REQUEST_BUDGETS = {
    "openrouter-free": 45, "cohere-trial": 20, "huggingface-inference": 50,
    "kilo-anon-trial": 100, "nvidia-nim": 500, "sambanova-free": 200, "ovhcloud-ai-endpoints": 200,
}
# Provider anonimi/di prova: mai per dati sensibili, etichettati in UI/status.
TRIAL_OR_ANON_PROVIDERS = {"cohere-trial", "kilo-anon-trial"}

TASKS = ("fast", "conversation", "reasoning", "coding", "planning", "research", "vision")

# Livelli privacy per provider: "sensitive" ammette solo no_retention/eu/locale.
PRIVACY_TIERS = {
    "groq-free": "no_retention", "cloudflare-workers-ai": "no_retention",
    "ovhcloud-ai-endpoints": "eu",
    "sambanova-free": "standard", "nvidia-nim": "standard",
    "openrouter-free": "standard", "huggingface-inference": "standard",
    "kilo-anon-trial": "trial", "cohere-trial": "trial",
    "gemini-free-optin": "trial", "llama.cpp-locale": "local",
}
SENSITIVE_ALLOWED_TIERS = {"no_retention", "eu", "local"}
# Cooldown (s) per classe di errore non-quota: mai aggirare i limiti, si
# aspetta e si ruota su un altro provider autorizzato.
ERROR_COOLDOWN_SECONDS = {"timeout": 300, "unreachable": 300, "slow": 300,
                          "http_5xx": 180, "auth": 3600, "quota": 900}
_SECRET_RE = re.compile(r"(?i)(password|api[-_ ]?key|token|secret|seed|iban|cvv)\s*[:=]\s*\S+")


def _redact(obj: Any) -> Any:
    """Checkpoint/metriche mai con segreti in chiaro."""
    if isinstance(obj, str):
        return _SECRET_RE.sub(r"\1=[REDACTED]", obj)
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if re.search(r"(?i)token|secret|password|api[-_]?key", str(k))
                    else _redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(v) for v in obj]
    return obj


def classify_provider_error(exc: BaseException) -> str:
    """quota | timeout | unreachable | http_5xx | auth | client | unknown."""
    if quota_status_code(exc) is not None:
        return "quota"
    name = type(exc).__name__.lower()
    if isinstance(exc, (TimeoutError, FutureTimeout)) or "timeout" in name:
        return "timeout"
    if any(k in name for k in ("connect", "network", "dns", "ssl", "proxy")):
        return "unreachable"
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None) or getattr(exc, "status_code", None)
    try:
        code = int(code) if code is not None else None
    except (TypeError, ValueError):
        code = None
    if code is not None:
        if code == 408:
            return "timeout"
        if code in (401, 407):
            return "auth"
        if code >= 500:
            return "http_5xx"
        if code >= 400:
            return "client"
    msg = str(exc).lower()
    if any(k in msg for k in ("timed out", "timeout", "deadline")):
        return "timeout"
    if any(k in msg for k in ("connection", "unreachable", "name resolution",
                              "getaddrinfo", "refused", "reset by peer")):
        return "unreachable"
    return "unknown"


@dataclass(slots=True)
class ProviderHealth:
    """Stato di un provider per API/UI (dataclass serializzabile)."""
    name: str
    model: str = ""
    state: str = "unknown"  # ready|cooldown|budget_exceeded|disabled|unconfigured|degraded|down
    configured: bool = False
    enabled: bool = True
    privacy_tier: str = "standard"
    priority: float | None = None
    cooldown_until: float | None = None
    retry_in_seconds: int | None = None
    quota: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class RouteCheckpoint:
    """Stato/contesto/piano/risultato di una richiesta instradata.

    status: working | completed | suspended | failed. `completed` e
    `suspended`/`awaiting_confirmation` non si confondono mai.
    """
    idempotency_key: str
    status: str
    task: str = "conversation"
    context: dict = field(default_factory=dict)
    plan: dict = field(default_factory=dict)
    result: dict | None = None
    attempts: int = 0
    next_retry_at: float | None = None
    created_at: float = 0.0
    updated_at: float = 0.0

    def as_dict(self) -> dict:
        return asdict(self)


# Catene per compito, in ordine di priorità privacy: prima chi dichiara di non
# trattenere i dati (Groq/Cloudflare), poi gli altri free, Gemini sempre ultimo.
# La vision parte da Cloudflare/NVIDIA perché i modelli Groq gpt-oss non vedono immagini.
TASK_CHAINS: dict[str, list[str]] = {
    "fast": ["groq-free", "cloudflare-workers-ai", "sambanova-free", "nvidia-nim",
             "ovhcloud-ai-endpoints", "openrouter-free", "huggingface-inference",
             "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "conversation": ["groq-free", "cloudflare-workers-ai", "ovhcloud-ai-endpoints",
                     "sambanova-free", "nvidia-nim", "openrouter-free",
                     "huggingface-inference", "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "reasoning": ["groq-free", "cloudflare-workers-ai", "nvidia-nim", "sambanova-free",
                  "ovhcloud-ai-endpoints", "openrouter-free", "huggingface-inference",
                  "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "coding": ["groq-free", "cloudflare-workers-ai", "sambanova-free", "nvidia-nim",
               "ovhcloud-ai-endpoints", "openrouter-free", "huggingface-inference",
               "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "planning": ["groq-free", "cloudflare-workers-ai", "nvidia-nim", "ovhcloud-ai-endpoints",
                 "sambanova-free", "openrouter-free", "huggingface-inference",
                 "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "research": ["groq-free", "cloudflare-workers-ai", "ovhcloud-ai-endpoints", "nvidia-nim",
                 "sambanova-free", "openrouter-free", "huggingface-inference",
                 "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "vision": ["cloudflare-workers-ai", "nvidia-nim", "openrouter-free",
               "huggingface-inference", "groq-free", "sambanova-free",
               "ovhcloud-ai-endpoints", "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
}


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _env_number(name: str) -> float | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _budget_env_name(provider: str, kind: str) -> str:
    """JARVIS_BUDGET_<PROVIDER>_<REQUESTS|TOKENS>, es. JARVIS_BUDGET_GROQ_FREE_REQUESTS."""
    slug = provider.upper().replace("-", "_")
    return f"JARVIS_BUDGET_{slug}_{kind.upper()}"


def retry_after_seconds(exc: BaseException) -> float | None:
    """Estrae Retry-After (secondi o data HTTP) dall'eccezione httpx, se presente."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or {}
    raw = None
    try:
        raw = headers.get("Retry-After") or headers.get("retry-after")
    except AttributeError:
        raw = None
    if not raw:
        return None
    raw = str(raw).strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
        if when is not None:
            return max(0.0, when.timestamp() - time.time())
    except (TypeError, ValueError):
        pass
    return None


def quota_status_code(exc: BaseException) -> int | None:
    """Codice HTTP se l'errore è di quota (429/402/403), altrimenti None."""
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    if code is None:
        code = getattr(exc, "status_code", None)
    try:
        code = int(code) if code is not None else None
    except (TypeError, ValueError):
        return None
    return code if code in QUOTA_STATUS_CODES else None


class QuotaTracker:
    """Uso giornaliero per provider + cooldown persistiti su SQLite."""

    def __init__(self, db_path: str | Path = "data/jarvis_system.sqlite3"):
        self.path = Path(db_path)
        self._lock = threading.RLock()
        if self.path.parent and str(self.path.parent) != "":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("""CREATE TABLE IF NOT EXISTS provider_usage(
              provider TEXT, day TEXT, requests INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0,
              neurons REAL DEFAULT 0, PRIMARY KEY(provider,day))""")
            c.execute("""CREATE TABLE IF NOT EXISTS provider_cooldown(
              provider TEXT PRIMARY KEY, until REAL NOT NULL,
              reason TEXT DEFAULT '', updated_at REAL NOT NULL)""")
            # Ciclo 4: metriche/eventi/priorità/checkpoint persistenti.
            c.executescript("""
            CREATE TABLE IF NOT EXISTS provider_metrics(
              provider TEXT NOT NULL, model TEXT NOT NULL DEFAULT '',
              requests INTEGER NOT NULL DEFAULT 0, successes INTEGER NOT NULL DEFAULT 0,
              failures INTEGER NOT NULL DEFAULT 0, quota_errors INTEGER NOT NULL DEFAULT 0,
              timeouts INTEGER NOT NULL DEFAULT 0, unreachable INTEGER NOT NULL DEFAULT 0,
              slow INTEGER NOT NULL DEFAULT 0, total_latency_ms REAL NOT NULL DEFAULT 0,
              last_latency_ms REAL, last_error TEXT NOT NULL DEFAULT '',
              last_status TEXT NOT NULL DEFAULT '', last_used_at REAL,
              tokens INTEGER NOT NULL DEFAULT 0, neurons REAL NOT NULL DEFAULT 0,
              cost_eur REAL NOT NULL DEFAULT 0, PRIMARY KEY(provider, model));
            CREATE TABLE IF NOT EXISTS provider_events(
              id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
              provider TEXT NOT NULL, model TEXT NOT NULL DEFAULT '',
              task TEXT NOT NULL DEFAULT '', event TEXT NOT NULL,
              detail TEXT NOT NULL DEFAULT '', latency_ms REAL);
            CREATE INDEX IF NOT EXISTS idx_provider_events
              ON provider_events(provider, id);
            CREATE TABLE IF NOT EXISTS provider_priorities(
              task TEXT NOT NULL, provider TEXT NOT NULL, priority REAL NOT NULL,
              updated_at REAL NOT NULL, PRIMARY KEY(task, provider));
            CREATE TABLE IF NOT EXISTS router_checkpoints(
              idempotency_key TEXT PRIMARY KEY, status TEXT NOT NULL,
              task TEXT NOT NULL DEFAULT 'conversation',
              context TEXT NOT NULL DEFAULT '{}', plan TEXT NOT NULL DEFAULT '{}',
              result TEXT, attempts INTEGER NOT NULL DEFAULT 0,
              next_retry_at REAL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_router_checkpoints
              ON router_checkpoints(status, next_retry_at);
            """)
            # Migrazione additiva: campioni reali di primo token per p50/p95.
            cols = {r[1] for r in c.execute(
                "PRAGMA table_info(provider_events)")}
            if "first_token_ms" not in cols:
                c.execute("ALTER TABLE provider_events "
                          "ADD COLUMN first_token_ms REAL")
            c.commit()

    def record(self, provider: str, tokens: int = 0, neurons: float = 0) -> None:
        day = time.strftime("%Y-%m-%d", time.gmtime())
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("""INSERT INTO provider_usage(provider,day,requests,tokens,neurons) VALUES(?,?,1,?,?)
              ON CONFLICT(provider,day) DO UPDATE SET requests=requests+1,
              tokens=tokens+excluded.tokens, neurons=neurons+excluded.neurons""",
              (provider, day, tokens, neurons))
            c.commit()

    def today(self) -> list[dict]:
        day = time.strftime("%Y-%m-%d", time.gmtime())
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            return [dict(r) for r in c.execute(
                "SELECT * FROM provider_usage WHERE day=?", (day,)).fetchall()]

    def usage_for(self, provider: str) -> dict:
        for row in self.today():
            if row["provider"] == provider:
                return row
        return {"provider": provider, "requests": 0, "tokens": 0, "neurons": 0.0}

    # --- circuit breaker: cooldown persistito ---
    def set_cooldown(self, provider: str, seconds: float, reason: str = "") -> float:
        until = time.time() + max(0.0, float(seconds))
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("""INSERT INTO provider_cooldown(provider,until,reason,updated_at)
              VALUES(?,?,?,?) ON CONFLICT(provider) DO UPDATE SET
              until=excluded.until, reason=excluded.reason, updated_at=excluded.updated_at""",
              (provider, until, reason, time.time()))
            c.commit()
        return until

    def cooldown_until(self, provider: str) -> float | None:
        with self._lock, sqlite3.connect(self.path) as c:
            row = c.execute("SELECT until FROM provider_cooldown WHERE provider=?",
                            (provider,)).fetchone()
        if not row:
            return None
        until = float(row[0])
        return until if until > time.time() else None

    def active_cooldowns(self) -> dict[str, dict]:
        now = time.time()
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            rows = c.execute(
                "SELECT provider,until,reason FROM provider_cooldown WHERE until>?",
                (now,)).fetchall()
        return {r["provider"]: {"until": r["until"], "reason": r["reason"],
                                 "retry_in_seconds": round(r["until"] - now)}
                for r in rows}

    def clear_cooldown(self, provider: str) -> None:
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("DELETE FROM provider_cooldown WHERE provider=?", (provider,))
            c.commit()

    # --- metriche persistenti (provider/modello) + cronologia cambi ---
    def record_attempt(self, provider: str, model: str = "", *, task: str = "",
                       ok: bool, error_kind: str = "", latency_ms: float | None = None,
                       tokens: int = 0, neurons: float = 0, cost_eur: float = 0.0,
                       detail: str = "",
                       first_token_ms: float | None = None) -> None:
        now = time.time()
        cols = {"quota_errors": error_kind == "quota",
                "timeouts": error_kind == "timeout",
                "unreachable": error_kind in ("unreachable", "http_5xx"),
                "slow": error_kind == "slow"}
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("""INSERT INTO provider_metrics(provider,model,requests,successes,
              failures,quota_errors,timeouts,unreachable,slow,total_latency_ms,
              last_latency_ms,last_error,last_status,last_used_at,tokens,neurons,cost_eur)
              VALUES(?,?,1,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
              ON CONFLICT(provider,model) DO UPDATE SET
              requests=requests+1, successes=successes+excluded.successes,
              failures=failures+excluded.failures,
              quota_errors=quota_errors+excluded.quota_errors,
              timeouts=timeouts+excluded.timeouts,
              unreachable=unreachable+excluded.unreachable,
              slow=slow+excluded.slow,
              total_latency_ms=total_latency_ms+excluded.total_latency_ms,
              last_latency_ms=excluded.last_latency_ms,
              last_error=excluded.last_error, last_status=excluded.last_status,
              last_used_at=excluded.last_used_at, tokens=tokens+excluded.tokens,
              neurons=neurons+excluded.neurons, cost_eur=cost_eur+excluded.cost_eur""",
              (provider, model or "", 1 if ok else 0, 0 if ok else 1,
               int(cols["quota_errors"]), int(cols["timeouts"]),
               int(cols["unreachable"]), int(cols["slow"]),
               float(latency_ms or 0), latency_ms,
               ("" if ok else _redact(str(detail))[:300]),
               "ok" if ok else (error_kind or "error"), now,
               int(tokens or 0), float(neurons or 0), float(cost_eur or 0)))
            c.execute("INSERT INTO provider_events(ts,provider,model,task,event,detail,latency_ms,first_token_ms)"
                      " VALUES(?,?,?,?,?,?,?,?)",
                      (now, provider, model or "", task,
                       "success" if ok else f"error:{error_kind or 'unknown'}",
                       _redact(str(detail))[:500], latency_ms, first_token_ms))
            c.commit()

    def record_event(self, provider: str, event: str, *, model: str = "",
                     task: str = "", detail: str = "") -> None:
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("INSERT INTO provider_events(ts,provider,model,task,event,detail)"
                      " VALUES(?,?,?,?,?,?)",
                      (time.time(), provider, model, task, event,
                       _redact(str(detail))[:500]))
            c.commit()

    def metrics(self, provider: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM provider_metrics", []
        if provider:
            q += " WHERE provider=?"; args.append(provider)
        q += " ORDER BY provider, model"
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            rows = [dict(r) for r in c.execute(q, args).fetchall()]
        # p50/p95 REALI dai campioni di primo token registrati: nessuna
        # stima da media. Senza campioni restano None (prior dichiarato).
        with self._lock, sqlite3.connect(self.path) as c:
            samples: dict[tuple[str, str], list[float]] = {}
            for prov, model, ms in c.execute(
                    "SELECT provider,model,first_token_ms FROM provider_events "
                    "WHERE first_token_ms IS NOT NULL"):
                samples.setdefault((prov, model or ""), []).append(float(ms))

        def pct(values: list[float], p: float) -> float | None:
            if not values:
                return None
            ordered = sorted(values)
            idx = max(0, math.ceil(p / 100 * len(ordered)) - 1)
            return round(ordered[idx], 1)

        for r in rows:
            req = r["requests"] or 0
            r["avg_latency_ms"] = round(r["total_latency_ms"] / req, 1) if req else None
            r["success_rate"] = round(r["successes"] / req, 3) if req else None
            vals = samples.get((r["provider"], r["model"] or ""), [])
            r["first_token_samples"] = len(vals)
            r["p50_first_token_ms"] = pct(vals, 50)
            r["p95_first_token_ms"] = pct(vals, 95)
        return rows

    def events(self, limit: int = 100, provider: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM provider_events", []
        if provider:
            q += " WHERE provider=?"; args.append(provider)
        q += " ORDER BY id DESC LIMIT ?"; args.append(max(1, min(limit, 1000)))
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            return [dict(r) for r in c.execute(q, args).fetchall()]

    # --- priorità configurabili persistenti (task '*' = globale) ---
    def set_priority(self, provider: str, priority: float, task: str = "*") -> dict:
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("INSERT INTO provider_priorities(task,provider,priority,updated_at)"
                      " VALUES(?,?,?,?) ON CONFLICT(task,provider) DO UPDATE SET"
                      " priority=excluded.priority, updated_at=excluded.updated_at",
                      (task, provider, float(priority), time.time()))
            c.commit()
        self.record_event(provider, "priority_changed", task=task,
                          detail=f"priority={priority} task={task}")
        return {"provider": provider, "task": task, "priority": float(priority)}

    def priorities(self, task: str = "*") -> dict[str, float]:
        with self._lock, sqlite3.connect(self.path) as c:
            rows = c.execute("SELECT provider,priority FROM provider_priorities"
                             " WHERE task IN ('*',?) ORDER BY CASE task WHEN '*' THEN 0 ELSE 1 END",
                             (task,)).fetchall()
        return {r[0]: float(r[1]) for r in rows}  # specifico vince sul globale

    def clear_priority(self, provider: str, task: str = "*") -> bool:
        with self._lock, sqlite3.connect(self.path) as c:
            cur = c.execute("DELETE FROM provider_priorities WHERE task=? AND provider=?",
                            (task, provider)); c.commit()
            return cur.rowcount > 0

    # --- checkpoint richieste (idempotenza / sospensione / ripresa) ---
    def save_checkpoint(self, cp: RouteCheckpoint) -> RouteCheckpoint:
        now = time.time()
        cp.created_at = cp.created_at or now
        cp.updated_at = now
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("""INSERT INTO router_checkpoints(idempotency_key,status,task,
              context,plan,result,attempts,next_retry_at,created_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?,?,?)
              ON CONFLICT(idempotency_key) DO UPDATE SET status=excluded.status,
              task=excluded.task, context=excluded.context, plan=excluded.plan,
              result=excluded.result, attempts=excluded.attempts,
              next_retry_at=excluded.next_retry_at, updated_at=excluded.updated_at""",
              (cp.idempotency_key, cp.status, cp.task,
               json.dumps(_redact(cp.context), ensure_ascii=False, default=str)[:60000],
               json.dumps(_redact(cp.plan), ensure_ascii=False, default=str)[:20000],
               json.dumps(_redact(cp.result), ensure_ascii=False, default=str)[:60000]
               if cp.result is not None else None,
               cp.attempts, cp.next_retry_at, cp.created_at, cp.updated_at))
            c.commit()
        return cp

    @staticmethod
    def _checkpoint_row(r) -> RouteCheckpoint:
        return RouteCheckpoint(
            idempotency_key=r["idempotency_key"], status=r["status"], task=r["task"],
            context=json.loads(r["context"] or "{}"), plan=json.loads(r["plan"] or "{}"),
            result=json.loads(r["result"]) if r["result"] else None,
            attempts=r["attempts"], next_retry_at=r["next_retry_at"],
            created_at=r["created_at"], updated_at=r["updated_at"])

    def get_checkpoint(self, idempotency_key: str) -> RouteCheckpoint | None:
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            r = c.execute("SELECT * FROM router_checkpoints WHERE idempotency_key=?",
                          (idempotency_key,)).fetchone()
        return self._checkpoint_row(r) if r else None

    def list_checkpoints(self, status: str | None = None,
                         limit: int = 50) -> list[RouteCheckpoint]:
        q, args = "SELECT * FROM router_checkpoints", []
        if status:
            q += " WHERE status=?"; args.append(status)
        q += " ORDER BY updated_at DESC LIMIT ?"; args.append(max(1, min(limit, 500)))
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            return [self._checkpoint_row(r) for r in c.execute(q, args).fetchall()]

    def due_checkpoints(self, now: float | None = None,
                        limit: int = 10) -> list[RouteCheckpoint]:
        now = time.time() if now is None else now
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            rows = c.execute("SELECT * FROM router_checkpoints WHERE status='suspended'"
                             " AND (next_retry_at IS NULL OR next_retry_at<=?)"
                             " ORDER BY next_retry_at LIMIT ?",
                             (now, max(1, min(limit, 100)))).fetchall()
        return [self._checkpoint_row(r) for r in rows]


class CloudProvider:
    name = "base"
    free_note = ""
    privacy_note = ""
    opt_in_env: str | None = None  # se impostato, serve il flag env per attivarlo

    @property
    def privacy_tier(self) -> str:
        return PRIVACY_TIERS.get(self.name, "standard")

    def enabled(self) -> bool:
        """False solo per provider opt-in senza flag esplicito (es. Gemini free)."""
        return _env_flag(self.opt_in_env) if self.opt_in_env else True

    def configured(self) -> bool:
        return False

    def model_for(self, task: str) -> str:
        return ""

    def supports_vision(self, task: str = "vision") -> bool:
        """Vision reale dal modello effettivo, non dal nome del compito.

        Un modello testuale (es. gpt-oss) non diventa vision perché il task
        si chiama "vision": contano solo modelli multimodali dichiarati.
        """
        model = ""
        try:
            model = str(self.model_for(task) or "").lower()
        except Exception:
            return False
        return bool(re.search(
            r"(vision|llava|moondream|pixtral|qwen[^/]*[-_]vl|"
            r"llama-3\.2-[^/]*vision|gemini-|gpt-4o|claude-3|"
            r"internvl|minicpm-v|smolvlm|paligemma)", model))

    def chat(self, messages: list[dict], task: str) -> dict:
        raise NotImplementedError

    def chat_stream(self, messages: list[dict], task: str,
                    timeout_s: float | None = None,
                    channel: str = "text") -> Iterator[dict]:
        """Fallback non-streaming dichiarato: un solo delta, mai duplicato."""
        out = self.chat(messages, task)
        if out.get("content"):
            yield {"type": "delta", "content": out["content"],
                   "provider": self.name, "model": out.get("model") or self.model_for(task),
                   "usage": out.get("usage") or {}, "streaming": False}


class CloudflareWorkersAI(CloudProvider):
    name = "cloudflare-workers-ai"
    free_note = ("10.000 Neurons/giorno gratuiti (verificato dic 2026); oltre, sul piano "
                 "Free le richieste falliscono fino al reset UTC.")
    privacy_note = "Cloudflare dichiara di non usare i dati dei clienti per addestrare modelli."
    MODELS = {"fast": "@cf/meta/llama-3.1-8b-instruct-fp8-fast",
              "conversation": "@cf/meta/llama-3.1-8b-instruct-fp8-fast",
              "reasoning": "@cf/openai/gpt-oss-20b",
              "coding": "@cf/qwen/qwen2.5-coder-32b-instruct",
              "planning": "@cf/openai/gpt-oss-20b",
              "research": "@cf/meta/llama-3.1-8b-instruct-fp8-fast",
              "vision": "@cf/meta/llama-3.2-11b-vision-instruct"}

    def __init__(self):
        self.account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
        self.token = os.environ.get("CLOUDFLARE_API_TOKEN", "")

    def configured(self):
        return bool(self.account and self.token)

    def model_for(self, task):
        return (os.environ.get("JARVIS_CLOUDFLARE_MODEL")
                or self.MODELS.get(task, self.MODELS["conversation"]))

    def chat(self, messages, task):
        model = self.model_for(task)
        url = f"https://api.cloudflare.com/client/v4/accounts/{self.account}/ai/run/{model}"
        with http_client(timeout=120) as c:
            r = c.post(url, headers={"Authorization": f"Bearer {self.token}"},
                       json={"messages": messages})
            r.raise_for_status()
            data = r.json()
        result = data.get("result", {})
        return {"ok": True, "content": result.get("response", ""), "provider": self.name,
                "model": model, "usage": result.get("usage", {})}


class HuggingFaceInference(CloudProvider):
    name = "huggingface-inference"
    free_note = "Quota free dell'account HF; limiti e modelli variano, oltre quota errori/crediti."
    privacy_note = "I prompt vanno al provider di inferenza scelto da HF: condizioni variabili."

    def __init__(self):
        self.token = os.environ.get("HF_TOKEN", "")
        self.model = os.environ.get("JARVIS_HF_MODEL", "Qwen/Qwen3-8B")

    def configured(self):
        return bool(self.token)

    def model_for(self, task):
        return self.model

    def chat(self, messages, task):
        with http_client(timeout=120) as c:
            r = c.post("https://router.huggingface.co/v1/chat/completions",
                       headers={"Authorization": f"Bearer {self.token}"},
                       json={"model": self.model, "messages": messages})
            r.raise_for_status()
            data = r.json()
        return {"ok": True, "content": data["choices"][0]["message"].get("content", ""),
                "provider": self.name, "model": self.model, "usage": data.get("usage", {})}

    def chat_stream(self, messages, task, timeout_s=None, channel="text"):
        prof = profile_for(task, channel if channel in ("voice", "text") else "text")
        with http_client(timeout=timeout_s or prof.attempt_timeout_s) as c:
            with c.stream("POST", "https://router.huggingface.co/v1/chat/completions",
                          headers={"Authorization": f"Bearer {self.token}"},
                          json={"model": self.model, "messages": messages,
                                "stream": True, "max_tokens": prof.max_tokens,
                                "temperature": prof.temperature}) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    delta = parse_sse_delta(line)
                    if delta:
                        yield {"type": "delta", "content": delta,
                               "provider": self.name, "model": self.model,
                               "streaming": True}


class OpenAICompatFree(CloudProvider):
    """Provider OpenAI-compatibile con free tier: chiave di Andrea solo in env del server.

    ``task_models`` mappa compito->modello; l'env ``model_env``, se impostata,
    forza un unico modello per tutti i compiti. ``opt_in_env`` rende il provider
    disattivato finché Andrea non imposta consapevolmente quel flag a 1.
    """

    def __init__(self, name: str, base_env: str, key_env: str, model_env: str,
                 default_base: str, default_model: str,
                 task_models: dict[str, str] | None = None,
                 free_note: str = "", privacy_note: str = "",
                 opt_in_env: str | None = None):
        self.name = name
        self.key_env = key_env
        self.model_env = model_env
        self.free_note = free_note or (
            "Free tier del provider; quote/termini del provider, chiave di Andrea fuori repo.")
        self.privacy_note = privacy_note
        self.opt_in_env = opt_in_env
        self.base = os.environ.get(base_env, default_base)
        self.key = os.environ.get(key_env, "")
        self.default_model = default_model
        self.task_models = dict(task_models or {})
        # Compatibilità: .model = modello di default (o override env).
        self.model = os.environ.get(model_env) or default_model

    def configured(self):
        return bool(self.key) and self.enabled()

    def model_for(self, task: str) -> str:
        override = os.environ.get(self.model_env)
        if override:
            return override
        return self.task_models.get(task, self.default_model)

    def chat(self, messages, task):
        model = self.model_for(task)
        with http_client(timeout=120) as c:
            r = c.post(f"{self.base.rstrip('/')}/chat/completions",
                       headers={"Authorization": f"Bearer {self.key}"},
                       json={"model": model, "messages": messages})
            r.raise_for_status()
            data = r.json()
        return {"ok": True, "content": data["choices"][0]["message"].get("content", ""),
                "provider": self.name, "model": model, "usage": data.get("usage", {})}

    def chat_stream(self, messages, task, timeout_s=None, channel="text"):
        model = self.model_for(task)
        prof = profile_for(task, channel if channel in ("voice", "text") else "text")
        with http_client(timeout=timeout_s or prof.attempt_timeout_s) as c:
            with c.stream("POST", f"{self.base.rstrip('/')}/chat/completions",
                          headers={"Authorization": f"Bearer {self.key}"},
                          json={"model": model, "messages": messages,
                                "stream": True,
                                "max_tokens": prof.max_tokens,
                                "temperature": prof.temperature}) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    delta = parse_sse_delta(line)
                    if delta:
                        yield {"type": "delta", "content": delta,
                               "provider": self.name, "model": model,
                               "streaming": True}


# Modelli Groq dic 2026: gpt-oss-120b per ragionamento/codice, gpt-oss-20b veloce.
GROQ_TASK_MODELS = {
    "fast": "openai/gpt-oss-20b",
    "conversation": "openai/gpt-oss-20b",
    "reasoning": "openai/gpt-oss-120b",
    "coding": "openai/gpt-oss-120b",
    "planning": "openai/gpt-oss-120b",
    "research": "openai/gpt-oss-120b",
    "vision": "openai/gpt-oss-20b",  # niente vision: la catena vision lo mette in coda
}


class AnonymousTrialProvider(CloudProvider):
    """Provider di PROVA anonimo senza chiave (Kilo AI Gateway, modelli :free).

    Opt-in esplicito JARVIS_ENABLE_KILO_TRIAL=1: i modelli free possono
    addestrarsi sui prompt secondo il catalogo Kilo, quindi mai dati
    sensibili e mai cervello principale. Nessun header Authorization:
    il gateway rifiuta chiavi inventate.
    """
    name = "kilo-anon-trial"
    free_note = ("PROVA anonima senza chiave: modelli :free Kilo, ~100-200 req/ora per IP "
                 "(verificato dic 2026, ricontrollare). Opt-in JARVIS_ENABLE_KILO_TRIAL=1.")
    privacy_note = ("ATTENZIONE PROVA: i modelli free Kilo possono usare i prompt per "
                    "addestramento/miglioramento. Mai dati personali o sensibili.")
    opt_in_env = "JARVIS_ENABLE_KILO_TRIAL"

    def __init__(self):
        self.base = os.environ.get("KILO_BASE_URL", "https://api.kilo.ai/api/gateway")
        self.model = os.environ.get("JARVIS_KILO_MODEL", "kilo-auto/free")

    def configured(self):
        return self.enabled()

    def model_for(self, task):
        return self.model

    def chat(self, messages, task):
        with http_client(timeout=90, follow_redirects=True) as c:
            r = c.post(f"{self.base.rstrip('/')}/chat/completions",
                       json={"model": self.model, "messages": messages})
            r.raise_for_status()
            data = r.json()
        return {"ok": True, "content": data["choices"][0]["message"].get("content", ""),
                "provider": self.name, "model": data.get("model", self.model),
                "usage": data.get("usage", {})}

    def chat_stream(self, messages, task, timeout_s=None, channel="text"):
        prof = profile_for(task, channel if channel in ("voice", "text") else "text")
        with http_client(timeout=timeout_s or prof.attempt_timeout_s,
                         follow_redirects=True) as c:
            with c.stream("POST", f"{self.base.rstrip('/')}/chat/completions",
                          json={"model": self.model, "messages": messages,
                                "stream": True, "max_tokens": prof.max_tokens,
                                "temperature": prof.temperature}) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    delta = parse_sse_delta(line)
                    if delta:
                        yield {"type": "delta", "content": delta,
                               "provider": self.name, "model": self.model,
                               "streaming": True}


def build_default_providers() -> list[CloudProvider]:
    """Tutti i provider free noti, in ordine di priorità privacy (Gemini ultimo/opt-in)."""
    return [
        OpenAICompatFree(
            "groq-free", "GROQ_BASE_URL", "GROQ_API_KEY", "JARVIS_GROQ_MODEL",
            "https://api.groq.com/openai/v1", "openai/gpt-oss-20b",
            task_models=GROQ_TASK_MODELS,
            free_note="Free tier Groq: limiti RPM/RPD/TPM per modello, senza carta.",
            privacy_note="Groq dichiara di non trattenere i dati di inferenza né usarli per addestramento (zero data retention di default)."),
        CloudflareWorkersAI(),
        OpenAICompatFree(
            "ovhcloud-ai-endpoints", "OVH_BASE_URL", "OVH_API_KEY", "JARVIS_OVH_MODEL",
            "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1",
            "Meta-Llama-3.3-70B-Instruct",
            free_note="OVHcloud AI Endpoints: tier gratuito con rate limit; base/modello via env, da verificare nel pannello OVH.",
            privacy_note="Provider europeo (OVHcloud, Francia): dati ospitati in UE secondo le condizioni OVH."),
        OpenAICompatFree(
            "sambanova-free", "SAMBANOVA_BASE_URL", "SAMBANOVA_API_KEY",
            "JARVIS_SAMBANOVA_MODEL", "https://api.sambanova.ai/v1",
            "Meta-Llama-3.3-70B-Instruct",
            free_note="SambaNova Cloud free tier: rate limit per modello, senza carta.",
            privacy_note="Condizioni SambaNova: verificare ritenzione dati nei termini aggiornati."),
        OpenAICompatFree(
            "nvidia-nim", "NVIDIA_BASE_URL", "NVIDIA_API_KEY", "JARVIS_NVIDIA_MODEL",
            "https://integrate.api.nvidia.com/v1", "meta/llama-3.3-70b-instruct",
            free_note="NVIDIA NIM (build.nvidia.com): accesso gratuito con limite ~40 richieste/minuto.",
            privacy_note="NVIDIA dichiara di non usare prompt/output degli endpoint di prova per addestrare modelli; verificare i termini."),
        OpenAICompatFree(
            "openrouter-free", "OPENROUTER_BASE_URL", "OPENROUTER_API_KEY",
            "JARVIS_OPENROUTER_MODEL", "https://openrouter.ai/api/v1",
            # Default specifico :free (niente alias generico): i modelli free
            # ruotano spesso, ricontrollare su openrouter.ai/models e cambiare
            # via JARVIS_OPENROUTER_MODEL senza toccare il codice.
            "meta-llama/llama-3.3-70b-instruct:free",
            free_note="OpenRouter modelli :free: ~20 RPM e quota giornaliera ridotta (50/giorno senza crediti); modello da ricontrollare.",
            privacy_note="I prompt vanno al provider a monte scelto da OpenRouter: privacy variabile per modello."),
        HuggingFaceInference(),
        AnonymousTrialProvider(),
        OpenAICompatFree(
            "cohere-trial", "COHERE_BASE_URL", "COHERE_API_KEY", "JARVIS_COHERE_MODEL",
            "https://api.cohere.com/compatibility/v1", "command-a-03-2025",
            free_note="Cohere: SOLO chiave trial (limiti bassi, uso non produttivo): OPT-IN con JARVIS_ENABLE_COHERE_TRIAL=1, mai percorso di serie.",
            privacy_note="Trial Cohere: verificare ritenzione/uso dati nei termini trial.",
            opt_in_env="JARVIS_ENABLE_COHERE_TRIAL"),
        OpenAICompatFree(
            "gemini-free-optin", "GEMINI_BASE_URL", "GEMINI_API_KEY", "JARVIS_GEMINI_MODEL",
            "https://generativelanguage.googleapis.com/v1beta/openai/",
            "gemini-2.5-flash",
            # PRIVACY: sul free tier Gemini Google dichiara di usare prompt e
            # risposte per migliorare i prodotti, e per app rivolte a utenti
            # EEA/UE richiede il tier a pagamento. Per questo è OPZIONALE e
            # disattivato di default: si attiva solo con JARVIS_ENABLE_GEMINI_FREE=1,
            # scelta consapevole di Andrea. Mai usarlo per dati sensibili.
            free_note="Gemini free tier: quote RPM/RPD per modello. OPT-IN: attivo solo con JARVIS_ENABLE_GEMINI_FREE=1.",
            privacy_note=("ATTENZIONE: free tier = Google può usare prompt/risposte per migliorare "
                          "i prodotti; per app EEA Google richiede il tier paid. Disattivato di default."),
            opt_in_env="JARVIS_ENABLE_GEMINI_FREE"),
    ]


class ProviderRouter:
    """Neural Router: failover reale tra provider gratuiti autorizzati.

    Failover su quota (429/402/403), timeout/lentezza, irraggiungibile,
    5xx e auth: cooldown persistito (Retry-After rispettato, mai aggirare
    i limiti) e passaggio al successivo in catena; in fondo emergenza
    locale, altrimenti sospensione con checkpoint e ripresa automatica
    (`resume_due_checkpoints`, chiamata dal worker) quando la quota torna.

    Privacy: `sensitive=True` (o privacy_level="sensitive") ammette solo
    provider no_retention/eu/locale; gli opt-in trial/anonimi restano
    esclusi. `allowed_providers` / env JARVIS_ALLOWED_PROVIDERS restringono
    ulteriormente. Priorità configurabili persistenti: `set_priority`.
    """

    def __init__(self, local_router, quota: QuotaTracker, daily_neuron_budget: float = 9500,
                 providers: list[CloudProvider] | None = None,
                 attempt_timeout_seconds: float | None = None,
                 slow_threshold_ms: float | None = None,
                 clock: Callable[[], float] = time.time):
        self.local = local_router
        self.quota = quota
        self.daily_neuron_budget = daily_neuron_budget
        self.providers: list[CloudProvider] = (
            list(providers) if providers is not None else build_default_providers())
        self._clock = clock
        self.attempt_timeout_seconds = (
            attempt_timeout_seconds if attempt_timeout_seconds is not None
            else _env_number("JARVIS_PROVIDER_ATTEMPT_TIMEOUT_SECONDS") or 90.0)
        self.slow_threshold_ms = (
            slow_threshold_ms if slow_threshold_ms is not None
            else _env_number("JARVIS_PROVIDER_SLOW_MS") or 45_000.0)
        self._last_provider: str | None = None
        # Priorità iniziali da env (persistite solo se non già impostate a mano).
        raw = os.environ.get("JARVIS_PROVIDER_PRIORITIES", "")
        for part in raw.split(","):
            if "=" in part:
                name, _, val = part.partition("=")
                try:
                    if name.strip() not in self.quota.priorities():
                        self.quota.set_priority(name.strip(), float(val))
                except ValueError:
                    pass

    # --- catene, priorità, privacy ---
    def chain_for(self, task: str) -> list[CloudProvider]:
        """Provider ordinati: priorità configurata, poi catena del compito."""
        order = TASK_CHAINS.get(task, TASK_CHAINS["conversation"])
        rank = {name: i for i, name in enumerate(order)}
        overrides = self.quota.priorities(task)
        seen: set[str] = set()
        unique = []
        for p in self.providers:
            if p.name not in seen:
                seen.add(p.name)
                unique.append(p)
        return sorted(unique, key=lambda p: (
            overrides.get(p.name, 100.0 + rank.get(p.name, len(order)) * 10.0),
            rank.get(p.name, len(order))))

    def set_priority(self, provider: str, priority: float,
                     task: str = "*") -> dict:
        """Priorità persistente (più bassa = provato prima). Per API/UI."""
        return self.quota.set_priority(provider, priority, task)

    def priorities(self, task: str = "conversation") -> list[dict]:
        overrides = self.quota.priorities(task)
        order = TASK_CHAINS.get(task, TASK_CHAINS["conversation"])
        rank = {name: i for i, name in enumerate(order)}
        return [{"provider": p.name,
                 "priority": overrides.get(p.name, 100.0 + rank.get(p.name, len(order)) * 10.0),
                 "configured": p.name in overrides,
                 "privacy_tier": PRIVACY_TIERS.get(p.name, "standard")}
                for p in self.chain_for(task)]

    def _allowed(self, provider: CloudProvider, *, sensitive: bool,
                 allowed_providers: set[str] | None) -> str | None:
        """None se ammesso, altrimenti motivo di esclusione (privacy/allowlist)."""
        if allowed_providers is not None and provider.name not in allowed_providers:
            return f"{provider.name}: non nella allowlist autorizzata"
        if sensitive and PRIVACY_TIERS.get(provider.name, "standard") \
                not in SENSITIVE_ALLOWED_TIERS:
            return (f"{provider.name}: escluso per dati sensibili "
                    f"(privacy {PRIVACY_TIERS.get(provider.name, 'standard')})")
        return None

    @staticmethod
    def _allowlist(allowed_providers) -> set[str] | None:
        if allowed_providers is not None:
            return {str(x) for x in allowed_providers}
        raw = os.environ.get("JARVIS_ALLOWED_PROVIDERS", "").strip()
        return {x.strip() for x in raw.split(",") if x.strip()} or None

    def budget_for(self, provider: CloudProvider) -> dict:
        """Budget giornaliero (richieste/token) da env + Neurons per Cloudflare."""
        usage = self.quota.usage_for(provider.name)
        out: dict[str, dict] = {}
        limits = {
            "requests": _env_number(_budget_env_name(provider.name, "requests")),
            "tokens": _env_number(_budget_env_name(provider.name, "tokens")),
        }
        # Budget zero-costi di serie: tetti prudenti sotto le quote free note,
        # così JARVIS si ferma PRIMA di qualsiasi soglia a pagamento.
        if limits["requests"] is None:
            limits["requests"] = DEFAULT_DAILY_REQUEST_BUDGETS.get(provider.name)
        if provider.name == "cloudflare-workers-ai":
            limits["neurons"] = float(self.daily_neuron_budget)
        for kind, limit in limits.items():
            if limit is None:
                continue
            used = float(usage.get(kind) or 0)
            ratio = (used / limit) if limit > 0 else 1.0
            out[kind] = {"limit": limit, "used": used, "ratio": round(ratio, 3),
                         "remaining": max(0.0, limit - used),
                         "warning": ratio >= BUDGET_WARNING_RATIO,
                         "exceeded": used >= limit}
        return out

    def _budget_exceeded(self, provider: CloudProvider) -> str | None:
        for kind, info in self.budget_for(provider).items():
            if info["exceeded"]:
                return (f"{provider.name}: budget giornaliero {kind} raggiunto "
                        f"({info['used']:.0f}/{info['limit']:.0f})")
        return None

    # --- metriche / stato per API ---
    def provider_metrics(self, provider: str | None = None) -> list[dict]:
        """Metriche persistenti per provider/modello (latenza, errori, costi)."""
        return self.quota.metrics(provider)

    def route_history(self, limit: int = 100,
                      provider: str | None = None) -> list[dict]:
        """Cronologia tentativi/cambi provider (più recenti prima)."""
        return self.quota.events(limit=limit, provider=provider)

    def provider_health(self, task: str = "conversation") -> list[ProviderHealth]:
        cooldowns = self.quota.active_cooldowns()
        metrics = {(m["provider"], m["model"]): m for m in self.quota.metrics()}
        prio = {p["provider"]: p["priority"] for p in self.priorities(task)}
        out = []
        for p in self.chain_for(task):
            model = ""
            try:
                model = p.model_for(task)
            except Exception:
                pass
            budget = self.budget_for(p)
            cd = cooldowns.get(p.name)
            if not p.enabled():
                state = "disabled"
            elif not p.configured():
                state = "unconfigured"
            elif cd:
                state = "cooldown"
            elif any(b["exceeded"] for b in budget.values()):
                state = "budget_exceeded"
            else:
                m = metrics.get((p.name, model)) or {}
                state = "degraded" if m.get("last_status") not in (None, "", "ok") \
                    else "ready"
            out.append(ProviderHealth(
                name=p.name, model=model, state=state,
                configured=p.configured(), enabled=p.enabled(),
                privacy_tier=PRIVACY_TIERS.get(p.name, "standard"),
                priority=prio.get(p.name),
                cooldown_until=cd["until"] if cd else None,
                retry_in_seconds=cd["retry_in_seconds"] if cd else None,
                quota=budget,
                metrics=metrics.get((p.name, model)) or {}))
        return out

    def ui_snapshot(self) -> dict:
        """Stato leggero per il polling UI: niente budget/metriche/storico.

        Solo ciò che serve a derivare lo stato del nucleo (configurato,
        abilitato, cooldown, modelli locali), con una sola lettura DB.
        """
        cooldowns = self.quota.active_cooldowns()
        providers = []
        for p in self.providers:
            enabled, configured = p.enabled(), p.configured()
            state = ("disabled" if not enabled else
                     "unconfigured" if not configured else
                     "cooldown" if p.name in cooldowns else "ready")
            providers.append({"name": p.name, "configured": configured,
                              "enabled": enabled, "state": state,
                              "in_cooldown": p.name in cooldowns})
        try:
            local_models = self.local.available_models()
        except Exception:
            local_models = []
        return {"providers": providers,
                "local_accelerator_models": local_models}

    def status(self) -> dict:
        usage = {u["provider"]: u for u in self.quota.today()}
        cooldowns = self.quota.active_cooldowns()
        health = {h.name: h for h in self.provider_health()}
        providers, warnings = [], []
        for p in self.providers:
            budget = self.budget_for(p)
            for kind, info in budget.items():
                if info["warning"]:
                    warnings.append(
                        f"{p.name}: budget {kind} al {info['ratio'] * 100:.0f}% "
                        f"({info['used']:.0f}/{info['limit']:.0f})")
            h = health.get(p.name)
            providers.append({
                "name": p.name,
                "configured": p.configured(),
                "enabled": p.enabled(),
                "opt_in_env": p.opt_in_env,
                "free_note": p.free_note,
                "privacy_note": p.privacy_note,
                "privacy_tier": PRIVACY_TIERS.get(p.name, "standard"),
                "state": h.state if h else "unknown",
                "model": h.model if h else "",
                "priority": h.priority if h else None,
                "usage_today": usage.get(p.name),
                "budget": budget,
                "metrics": h.metrics if h else {},
                "in_cooldown": p.name in cooldowns,
                "cooldown": cooldowns.get(p.name),
            })
        suspended = self.quota.list_checkpoints(status="suspended", limit=100)
        return {"providers": providers,
                "anti_charge": {
                    "policy": "budget zero: solo tier gratuiti, stop a quota, nessuna carta nei percorsi scelti",
                    "paid_providers_enabled": False,
                    "trial_or_anon_providers": sorted(TRIAL_OR_ANON_PROVIDERS),
                    "gemini_free_opt_in": _env_flag("JARVIS_ENABLE_GEMINI_FREE"),
                    "cohere_trial_opt_in": _env_flag("JARVIS_ENABLE_COHERE_TRIAL"),
                },
                "task_chains": TASK_CHAINS,
                "priorities": {t: self.priorities(t) for t in TASKS},
                "metrics": self.provider_metrics(),
                "history": self.route_history(limit=50),
                "suspended_checkpoints": [c.as_dict() for c in suspended],
                "attempt_timeout_seconds": self.attempt_timeout_seconds,
                "slow_threshold_ms": self.slow_threshold_ms,
                "warnings": warnings,
                "local_accelerator_models": self.local.available_models(),
                "daily_neuron_budget": self.daily_neuron_budget,
                "honesty": "Nessuna GPU cloud gratuita illimitata: quote reali tracciate, rotazione e fallback dichiarati."}

    # --- checkpoint / ripresa ---
    def checkpoint_status(self, idempotency_key: str) -> dict | None:
        cp = self.quota.get_checkpoint(idempotency_key)
        return cp.as_dict() if cp else None

    def list_suspended(self, limit: int = 50) -> list[dict]:
        return [c.as_dict() for c in
                self.quota.list_checkpoints(status="suspended", limit=limit)]

    def resume_due_checkpoints(self, limit: int = 5,
                               now: float | None = None) -> dict:
        """Riprende le richieste sospese quando la quota è tornata.

        Idempotente: una checkpoint `completed` non viene mai rieseguita;
        se la quota manca ancora torna `suspended` con nuovo next_retry_at.
        Chiamata dal CloudWorker a ogni giro (queue.py).
        """
        due = self.quota.due_checkpoints(now=now, limit=limit)
        results = []
        for cp in due:
            ctx = cp.context or {}
            out = self.chat(ctx.get("messages") or [], ctx.get("text", ""),
                            cp.task, idempotency_key=cp.idempotency_key,
                            sensitive=bool(ctx.get("sensitive")),
                            context=ctx, plan=cp.plan, _resume=True)
            results.append({"idempotency_key": cp.idempotency_key,
                            "ok": bool(out.get("ok")),
                            "status": out.get("checkpoint_status"),
                            "provider": out.get("provider")})
        return {"resumed": results, "count": len(results)}

    def _cooldown_seconds(self, exc: BaseException, code: int) -> float:
        hinted = retry_after_seconds(exc)
        if hinted is not None:
            return hinted
        override = _env_number("JARVIS_PROVIDER_COOLDOWN_SECONDS")
        if override is not None:
            return override
        return float(DEFAULT_COOLDOWN_SECONDS.get(code, 900))

    def _call_with_deadline(self, fn: Callable[[], dict]) -> dict:
        """Deadline per tentativo: oltre, failover (il thread abbandonato
        può ancora completare lato provider: consumo dichiarato, nessuna
        duplicazione locale del risultato)."""
        timeout = self.attempt_timeout_seconds
        if not timeout or timeout <= 0:
            return fn()
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jarvis-provider")
        future = pool.submit(fn)
        try:
            return future.result(timeout=timeout)
        except FutureTimeout as exc:
            raise TimeoutError(
                f"provider oltre la deadline di {timeout:.0f}s") from exc
        finally:
            pool.shutdown(wait=False, cancel_futures=True)


    def _stream_candidates(self, task: str, *, sensitive: bool,
                           allowlist: set[str] | None) -> tuple[list[Candidate], dict[str, CloudProvider], list[str]]:
        metrics = {(m["provider"], m["model"]): m for m in self.quota.metrics()}
        candidates: list[Candidate] = []
        by_name: dict[str, CloudProvider] = {}
        errors: list[str] = []
        for rank, provider in enumerate(self.chain_for(task)):
            by_name[provider.name] = provider
            if not provider.enabled():
                errors.append(f"{provider.name}: disattivato")
                continue
            excluded = self._allowed(provider, sensitive=sensitive,
                                     allowed_providers=allowlist)
            if excluded:
                errors.append(excluded)
                continue
            if not provider.configured():
                continue
            budget = self.budget_for(provider)
            ratio = max((float(v.get("ratio") or 0) for v in budget.values()),
                        default=0.0)
            model = provider.model_for(task)
            metric = metrics.get((provider.name, model)) or {}
            supports_vision = getattr(provider, "supports_vision", None)
            candidates.append(Candidate(
                name=provider.name, model=model,
                quality=0.85 if task in ("reasoning", "coding", "planning") else 0.75,
                privacy_tier=PRIVACY_TIERS.get(provider.name, "standard"),
                configured=True, enabled=True,
                # Vision solo se il modello effettivo è multimodale.
                vision=bool(supports_vision(task)) if callable(supports_vision) else False,
                cooldown_until=self.quota.cooldown_until(provider.name),
                budget_ratio=ratio,
                # p50/p95 reali dai campioni primo-token; senza campioni
                # None e il router usa il prior dichiarato, mai media*1.6.
                p50_ms=metric.get("p50_first_token_ms"),
                p95_ms=metric.get("p95_first_token_ms"),
                success_rate=metric.get("success_rate"),
                samples=int(metric.get("requests") or 0), chain_rank=rank))
        return candidates, by_name, errors

    @staticmethod
    def _estimate_usage(messages: list[dict], output: str,
                        provider_name: str = "") -> dict:
        """Usage stimato dichiarato (chars/4) quando il provider non lo dà."""
        def chars(value) -> int:
            if isinstance(value, str):
                return len(value)
            if isinstance(value, list):
                return sum(chars(v.get("text", "")) if isinstance(v, dict)
                           else chars(v) for v in value)
            return 0
        prompt = sum(chars(m.get("content", "")) for m in messages or []
                     if isinstance(m, dict))
        prompt_tokens = math.ceil(prompt / 4) if prompt else 0
        completion_tokens = math.ceil(len(output or "") / 4) if output else 0
        total = prompt_tokens + completion_tokens
        return {"prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total, "estimated": True,
                "neurons": (round(total * 0.05, 3)
                            if provider_name.startswith("cloudflare") else 0.0)}

    def _iter_provider_stream(self, provider, messages, task, timeout_s,
                              channel, first_token_deadline_ms):
        """Itera lo stream imponendo la deadline sul PRIMO contenuto.

        Il provider gira in un thread daemon con coda limitata: se il primo
        contenuto non arriva entro la deadline, il tentativo è abbandonato
        PRIMA di emettere nulla e il router passa al successivo. Dopo la
        prima emissione vale solo il timeout complessivo del tentativo:
        niente fallback che duplichi una risposta già iniziata.
        """
        fn = provider.chat_stream
        try:
            params = inspect.signature(fn).parameters
            accepts_channel = ("channel" in params or any(
                v.kind is inspect.Parameter.VAR_KEYWORD
                for v in params.values()))
        except (TypeError, ValueError):
            accepts_channel = False
        items: queue.Queue = queue.Queue(maxsize=32)
        stop = threading.Event()
        end = object()

        def offer(item) -> bool:
            while not stop.is_set():
                try:
                    items.put(item, timeout=0.05)
                    return True
                except queue.Full:
                    continue
            return False

        def produce():
            try:
                iterator = iter(
                    fn(messages, task, timeout_s, channel=channel)
                    if accepts_channel else fn(messages, task, timeout_s))
                for chunk in iterator:
                    if not offer(("chunk", chunk)):
                        return
            except BaseException as exc:  # propagata al consumatore
                offer(("error", exc))
            finally:
                offer(("end", end))

        thread = threading.Thread(target=produce, daemon=True,
                                  name="jarvis-provider-stream")
        thread.start()
        started = time.monotonic()
        first_deadline = started + max(0.001, first_token_deadline_ms / 1000)
        attempt_deadline = (started + timeout_s) if timeout_s else None
        emitted = False
        try:
            while True:
                limit = attempt_deadline if emitted else min(
                    first_deadline, attempt_deadline or first_deadline)
                remaining = limit - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        "primo token oltre la deadline di "
                        f"{first_token_deadline_ms:.0f}ms" if not emitted
                        else "tentativo oltre il timeout")
                try:
                    kind, value = items.get(timeout=remaining)
                except queue.Empty:
                    raise TimeoutError(
                        "primo token oltre la deadline di "
                        f"{first_token_deadline_ms:.0f}ms" if not emitted
                        else "tentativo oltre il timeout") from None
                if kind == "end":
                    return
                if kind == "error":
                    raise value
                content = value.get("content") or "" if isinstance(value, dict) else ""
                if content and not emitted:
                    if time.monotonic() > first_deadline:
                        raise TimeoutError(
                            "primo token oltre la deadline di "
                            f"{first_token_deadline_ms:.0f}ms")
                    emitted = True
                yield value
        finally:
            stop.set()

    def chat_stream(self, messages: list[dict], text: str,
                    task: str = "conversation", *, channel: str = "text",
                    sensitive: bool = False, privacy_level: str | None = None,
                    allowed_providers=None, complexity: int = 1,
                    first_token_deadline_ms: float | None = None) -> Iterator[dict]:
        """Streaming cloud selezionato da latency_router.

        Fallback solo prima del primo delta: dopo contenuto emesso un errore
        chiude il turno come parziale, senza far ripetere la risposta a un
        altro provider. Nessuna dipendenza da PC/LM Studio nel percorso cloud;
        il locale resta emergenza finale dichiarata se già disponibile.
        """
        sensitive = sensitive or privacy_level == "sensitive"
        allowlist = self._allowlist(allowed_providers)
        candidates, by_name, errors = self._stream_candidates(
            task, sensitive=sensitive, allowlist=allowlist)
        plan = plan_attempts(candidates, task=task, channel=channel,
                             complexity=complexity, sensitive=sensitive,
                             needs_vision=(task == "vision"))
        attempted: list[str] = []
        for name, model, timeout_s in plan.attempts:
            provider = by_name[name]
            attempted.append(name)
            started = time.perf_counter()
            emitted = False
            first_ms = None
            output_parts: list[str] = []
            reported_usage: dict = {}
            deadline_ms = (first_token_deadline_ms
                           if first_token_deadline_ms is not None
                           else plan.first_token_deadline_ms)
            try:
                for chunk in self._iter_provider_stream(
                        provider, messages, task, timeout_s, channel,
                        deadline_ms):
                    if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
                        reported_usage = chunk["usage"]
                    content = chunk.get("content") or ""
                    if not content:
                        continue
                    output_parts.append(content)
                    if first_ms is None:
                        first_ms = (time.perf_counter() - started) * 1000
                    emitted = True
                    yield {"type": "delta", "content": content,
                           "provider": name,
                           "model": chunk.get("model") or model,
                           "source": "cloud", "task": task,
                           "streaming": bool(chunk.get("streaming", True)),
                           "attempted": list(attempted),
                           "first_token_ms": round(first_ms, 1)}
                if not emitted:
                    raise RuntimeError("risposta provider vuota")
            except Exception as exc:
                latency_ms = (time.perf_counter() - started) * 1000
                kind = classify_provider_error(exc)
                code = quota_status_code(exc)
                if kind == "quota" and code is not None:
                    self.quota.set_cooldown(name, self._cooldown_seconds(exc, code),
                                            f"HTTP {code} quota")
                elif kind in ERROR_COOLDOWN_SECONDS:
                    self.quota.set_cooldown(
                        name, retry_after_seconds(exc)
                        or float(ERROR_COOLDOWN_SECONDS[kind]), kind)
                usage = self._estimate_usage(
                    messages, "".join(output_parts), name) if emitted else {}
                if emitted:
                    self.quota.record(name, int(usage.get("total_tokens") or 0),
                                      float(usage.get("neurons") or 0))
                self.quota.record_attempt(
                    name, model, task=task, ok=False, error_kind=kind,
                    latency_ms=latency_ms, detail=str(exc),
                    tokens=int(usage.get("total_tokens") or 0),
                    neurons=float(usage.get("neurons") or 0),
                    first_token_ms=first_ms)
                errors.append(f"{name}: {kind}")
                if emitted:
                    yield {"type": "error", "error": "Risposta interrotta, signore.",
                           "provider": name, "model": model, "source": "cloud",
                           "task": task, "partial": True,
                           "attempted": list(attempted),
                           "fallback_errors": errors}
                    return
                continue
            latency_ms = (time.perf_counter() - started) * 1000
            if reported_usage.get("total_tokens"):
                usage = {**reported_usage, "estimated": False}
                usage.setdefault("neurons", round(
                    int(usage["total_tokens"]) * 0.05, 3)
                    if name.startswith("cloudflare") else 0.0)
            else:
                usage = self._estimate_usage(
                    messages, "".join(output_parts), name)
            self.quota.record(name, int(usage.get("total_tokens") or 0),
                              float(usage.get("neurons") or 0))
            self.quota.record_attempt(
                name, model, task=task, ok=True, latency_ms=latency_ms,
                tokens=int(usage.get("total_tokens") or 0),
                neurons=float(usage.get("neurons") or 0),
                first_token_ms=first_ms,
                detail=f"stream first_token_ms={first_ms:.1f}")
            self.quota.clear_cooldown(name)
            self._last_provider = name
            yield {"type": "done", "provider": name, "model": model,
                   "source": "cloud", "task": task,
                   "attempted": list(attempted), "fallback_errors": errors,
                   "first_token_ms": round(first_ms or latency_ms, 1),
                   "latency_ms": round(latency_ms, 1), "usage": usage,
                   "selection": {"deadline_ms": plan.first_token_deadline_ms,
                                 "attempts": [a[0] for a in plan.attempts]}}
            return
        # Emergenza locale opzionale: non richiesta per funzionare in cloud.
        emergency = getattr(self.local, "chat_stream", None)
        if callable(emergency):
            emitted = False
            try:
                for chunk in emergency(messages, text_for_route=text):
                    if chunk.get("type") == "delta" and chunk.get("content"):
                        emitted = True
                        yield {**chunk, "source": "llama.cpp-locale",
                               "task": task, "attempted": attempted,
                               "fallback_errors": errors, "emergency_local": True}
                    elif chunk.get("type") == "done" and emitted:
                        yield {**chunk, "source": "llama.cpp-locale",
                               "task": task, "attempted": attempted,
                               "fallback_errors": errors, "emergency_local": True}
                        return
                if emitted:
                    yield {"type": "done", "source": "llama.cpp-locale",
                           "task": task, "attempted": attempted,
                           "fallback_errors": errors, "emergency_local": True}
                    return
            except Exception as exc:
                errors.append(f"llama.cpp-locale: {classify_provider_error(exc)}")
        yield {"type": "error",
               "error": "Mi perdoni, signore: in questo momento non riesco a rispondere per intero.",
               "source": "none", "task": task, "attempted": attempted,
               "fallback_errors": errors, "queue_suggested": True,
               "suspended": True}

    def chat(self, messages: list[dict], text: str, task: str = "conversation",
             *, sensitive: bool = False, privacy_level: str | None = None,
             allowed_providers=None, idempotency_key: str | None = None,
             context: dict | None = None, plan: dict | None = None,
             _resume: bool = False) -> dict:
        sensitive = sensitive or privacy_level == "sensitive"
        allowlist = self._allowlist(allowed_providers)
        # Idempotenza: risultato già completato -> mai una seconda chiamata.
        checkpoint = None
        if idempotency_key:
            checkpoint = self.quota.get_checkpoint(idempotency_key)
            if checkpoint and checkpoint.status == "completed" \
                    and checkpoint.result:
                return {**checkpoint.result, "deduplicated": True,
                        "checkpoint_status": "completed",
                        "idempotency_key": idempotency_key}
            if checkpoint and checkpoint.status == "suspended" and not _resume \
                    and checkpoint.next_retry_at \
                    and checkpoint.next_retry_at > self._clock():
                return {"ok": False, "source": "none", "task": task,
                        "suspended": True, "queue_suggested": True,
                        "checkpoint_status": "suspended",
                        "idempotency_key": idempotency_key,
                        "retry_after_seconds": max(
                            0, round(checkpoint.next_retry_at - self._clock())),
                        "error": "Mi perdoni, signore: questa richiesta è in "
                                 "attesa e riprenderà da sola appena possibile.",
                        "user_message": "Richiesta in attesa, signore: "
                                        "riprenderà da sola appena possibile."}
            ctx = dict(context or {})
            ctx.setdefault("messages", messages)
            ctx.setdefault("text", text)
            ctx.setdefault("sensitive", sensitive)
            checkpoint = RouteCheckpoint(
                idempotency_key=idempotency_key, status="working", task=task,
                context=ctx, plan=dict(plan or (checkpoint.plan if checkpoint else {})),
                attempts=(checkpoint.attempts + 1) if checkpoint else 1,
                created_at=checkpoint.created_at if checkpoint else 0.0)
            self.quota.save_checkpoint(checkpoint)

        errors: list[str] = []
        attempted: list[str] = []
        attempts_detail: list[dict] = []
        retry_hints: list[float] = []
        for p in self.chain_for(task):
            if not p.enabled():
                errors.append(f"{p.name}: disattivato (opt-in {p.opt_in_env} non impostato)")
                continue
            excluded = self._allowed(p, sensitive=sensitive,
                                     allowed_providers=allowlist)
            if excluded:
                errors.append(excluded)
                continue
            if not p.configured():
                continue
            if task == "vision" and not (
                    callable(getattr(p, "supports_vision", None))
                    and p.supports_vision(task)):
                errors.append(f"{p.name}: modello non vision, escluso")
                continue
            cooldown = self.quota.cooldown_until(p.name)
            if cooldown is not None:
                errors.append(f"{p.name}: in cooldown per quota, riprova tra "
                              f"{max(0, round(cooldown - time.time()))}s")
                continue
            exceeded = self._budget_exceeded(p)
            if exceeded:
                errors.append(exceeded)
                continue
            attempted.append(p.name)
            model = ""
            try:
                model = p.model_for(task)
            except Exception:
                pass
            started = time.perf_counter()
            try:
                out = self._call_with_deadline(lambda p=p: p.chat(messages, task))
                if not out or not out.get("ok") or not str(
                        out.get("content") or "").strip():
                    raise RuntimeError(str((out or {}).get("error")
                                           or "risposta provider vuota/non ok"))
            except Exception as exc:  # failover: un provider giù non blocca gli altri
                latency_ms = (time.perf_counter() - started) * 1000
                kind = classify_provider_error(exc)
                code = quota_status_code(exc)
                if kind == "quota" and code is not None:
                    seconds = self._cooldown_seconds(exc, code)
                    retry_hints.append(seconds)
                    self.quota.set_cooldown(p.name, seconds, f"HTTP {code} quota")
                    errors.append(f"{p.name}: HTTP {code} quota esaurita, cooldown "
                                  f"{round(seconds)}s, passo al successivo")
                elif kind in ERROR_COOLDOWN_SECONDS:
                    seconds = float(ERROR_COOLDOWN_SECONDS[kind])
                    hinted = retry_after_seconds(exc)
                    if hinted is not None:
                        seconds = hinted
                    retry_hints.append(seconds)
                    self.quota.set_cooldown(p.name, seconds, kind)
                    errors.append(f"{p.name}: {kind} ({exc}), cooldown "
                                  f"{round(seconds)}s, passo al successivo")
                else:
                    errors.append(f"{p.name}: {exc}")
                self.quota.record_attempt(
                    p.name, model, task=task, ok=False, error_kind=kind,
                    latency_ms=latency_ms, detail=str(exc))
                attempts_detail.append({"provider": p.name, "model": model,
                                        "ok": False, "error_kind": kind,
                                        "latency_ms": round(latency_ms, 1)})
                continue
            latency_ms = (time.perf_counter() - started) * 1000
            usage = out.get("usage") or {}
            tokens = int(usage.get("total_tokens") or 0)
            neurons = float(usage.get("neurons") or
                            (tokens * 0.05 if p.name.startswith("cloudflare") else 0))
            cost_eur = float(usage.get("cost_eur") or usage.get("cost") or 0)
            slow = latency_ms > self.slow_threshold_ms
            self.quota.record(p.name, tokens, neurons)
            self.quota.record_attempt(
                p.name, out.get("model") or model, task=task, ok=True,
                error_kind="slow" if slow else "", latency_ms=latency_ms,
                tokens=tokens, neurons=neurons, cost_eur=cost_eur,
                detail="lento oltre soglia" if slow else "")
            if slow:
                # Risposta usata, ma il provider viene declassato a tempo:
                # la prossima richiesta prova prima un altro autorizzato.
                self.quota.set_cooldown(
                    p.name, ERROR_COOLDOWN_SECONDS["slow"],
                    f"lentezza {latency_ms:.0f}ms")
                errors.append(f"{p.name}: lento ({latency_ms:.0f}ms), "
                              "declassato temporaneamente")
            else:
                self.quota.clear_cooldown(p.name)
            if self._last_provider and self._last_provider != p.name:
                self.quota.record_event(
                    p.name, "provider_switch", model=out.get("model") or model,
                    task=task, detail=f"da {self._last_provider} a {p.name}")
            self._last_provider = p.name
            result = {**out, "source": "cloud", "task": task,
                      "attempted": attempted, "attempts": attempts_detail,
                      "failover": {"attempted": attempted,
                                   "switched": len(attempted) > 1,
                                   "provider": p.name},
                      "fallback_errors": errors,
                      "latency_ms": round(latency_ms, 1),
                      "checkpoint_status": "completed" if idempotency_key else None,
                      "idempotency_key": idempotency_key}
            if checkpoint is not None:
                checkpoint.status = "completed"
                checkpoint.result = {k: v for k, v in result.items()
                                     if k != "attempts"}
                checkpoint.next_retry_at = None
                self.quota.save_checkpoint(checkpoint)
            return result

        # Emergenza locale (modello proprio CPU/PC), mai simulazione.
        started = time.perf_counter()
        try:
            emergency = getattr(self.local, "emergency_chat", None)
            if callable(emergency):
                local = self._call_with_deadline(
                    lambda: emergency(messages, text_for_route=text))
            else:
                local = self._call_with_deadline(
                    lambda: self.local.chat(messages, text_for_route=text))
        except Exception as exc:
            local = {"ok": False, "error": str(exc),
                     "error_kind": classify_provider_error(exc)}
        latency_ms = (time.perf_counter() - started) * 1000
        if local.get("ok"):
            self.quota.record_attempt(
                "llama.cpp-locale", local.get("model") or "", task=task,
                ok=True, latency_ms=latency_ms, detail="emergenza locale")
            result = {**local, "source": "llama.cpp-locale", "task": task,
                      "attempted": attempted, "attempts": attempts_detail,
                      "fallback_errors": errors, "emergency_local": True,
                      "latency_ms": round(latency_ms, 1),
                      "checkpoint_status": "completed" if idempotency_key else None,
                      "idempotency_key": idempotency_key}
            if checkpoint is not None:
                checkpoint.status = "completed"
                checkpoint.result = result
                checkpoint.next_retry_at = None
                self.quota.save_checkpoint(checkpoint)
            return result
        self.quota.record_attempt(
            "llama.cpp-locale", "", task=task, ok=False,
            error_kind=local.get("error_kind") or "unreachable",
            latency_ms=latency_ms, detail=str(local.get("error") or ""))
        cooldowns = self.quota.active_cooldowns()
        candidates = [c["retry_in_seconds"] for c in cooldowns.values()] \
            + retry_hints
        retry_in = min(candidates) if candidates else 900
        result = {"ok": False, "source": "none", "task": task,
                  "attempted": attempted, "attempts": attempts_detail,
                  "fallback_errors": errors,
                  # Quote finite e locale assente: sospensione con ripresa
                  # automatica al reset, non perdita del compito.
                  "queue_suggested": True, "suspended": True,
                  "checkpoint_status": "suspended" if idempotency_key else None,
                  "idempotency_key": idempotency_key,
                  "retry_after_seconds": retry_in,
                  "error": ("Mi perdoni, signore: in questo momento non riesco a "
                            "elaborare la richiesta per intero. Posso accodarla e "
                            "riprovare da solo appena possibile; intanto resto "
                            "operativo in locale per novità, scadenze e progetti."),
                  "user_message": ("In questo momento non riesco a elaborarla per "
                                   "intero, signore: la accodo e riprovo da solo "
                                   "appena possibile."),
                  "failover": {"attempted": attempted,
                               "exhausted": True,
                               "retry_after_seconds": retry_in},
                  "local_error": local.get("error")}
        if checkpoint is not None:
            checkpoint.status = "suspended"
            checkpoint.result = result
            checkpoint.next_retry_at = self._clock() + float(retry_in)
            self.quota.save_checkpoint(checkpoint)
        return result
