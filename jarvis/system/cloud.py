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

import os
import sqlite3
import threading
import time
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx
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

# Catene per compito, in ordine di priorità privacy: prima chi dichiara di non
# trattenere i dati (Groq/Cloudflare), poi gli altri free, Gemini sempre ultimo.
# La vision parte da Cloudflare/NVIDIA perché i modelli Groq gpt-oss non vedono immagini.
TASK_CHAINS: dict[str, list[str]] = {
    "fast": ["groq-free", "cloudflare-workers-ai", "sambanova-free", "nvidia-nim",
             "ovhcloud-ai-endpoints", "openrouter-free", "huggingface-inference",
             "kilo-anon-trial", "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "conversation": ["groq-free", "cloudflare-workers-ai", "ovhcloud-ai-endpoints",
                     "sambanova-free", "nvidia-nim", "openrouter-free",
                     "huggingface-inference", "kilo-anon-trial", "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "reasoning": ["groq-free", "cloudflare-workers-ai", "nvidia-nim", "sambanova-free",
                  "ovhcloud-ai-endpoints", "openrouter-free", "huggingface-inference",
                  "kilo-anon-trial", "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "coding": ["groq-free", "cloudflare-workers-ai", "sambanova-free", "nvidia-nim",
               "ovhcloud-ai-endpoints", "openrouter-free", "huggingface-inference",
               "kilo-anon-trial", "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "planning": ["groq-free", "cloudflare-workers-ai", "nvidia-nim", "ovhcloud-ai-endpoints",
                 "sambanova-free", "openrouter-free", "huggingface-inference",
                 "kilo-anon-trial", "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "research": ["groq-free", "cloudflare-workers-ai", "ovhcloud-ai-endpoints", "nvidia-nim",
                 "sambanova-free", "openrouter-free", "huggingface-inference",
                 "kilo-anon-trial", "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
    "vision": ["cloudflare-workers-ai", "nvidia-nim", "openrouter-free",
               "huggingface-inference", "groq-free", "sambanova-free",
               "ovhcloud-ai-endpoints", "kilo-anon-trial", "kilo-anon-trial", "cohere-trial", "gemini-free-optin"],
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


class CloudProvider:
    name = "base"
    free_note = ""
    privacy_note = ""
    opt_in_env: str | None = None  # se impostato, serve il flag env per attivarlo

    def enabled(self) -> bool:
        """False solo per provider opt-in senza flag esplicito (es. Gemini free)."""
        return _env_flag(self.opt_in_env) if self.opt_in_env else True

    def configured(self) -> bool:
        return False

    def model_for(self, task: str) -> str:
        return ""

    def chat(self, messages: list[dict], task: str) -> dict:
        raise NotImplementedError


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
    def __init__(self, local_router, quota: QuotaTracker, daily_neuron_budget: float = 9500,
                 providers: list[CloudProvider] | None = None):
        self.local = local_router
        self.quota = quota
        self.daily_neuron_budget = daily_neuron_budget
        self.providers: list[CloudProvider] = (
            list(providers) if providers is not None else build_default_providers())

    # --- catene e budget ---
    def chain_for(self, task: str) -> list[CloudProvider]:
        """Provider ordinati secondo la catena del compito (ignoti in coda)."""
        order = TASK_CHAINS.get(task, TASK_CHAINS["conversation"])
        rank = {name: i for i, name in enumerate(order)}
        return sorted(self.providers, key=lambda p: rank.get(p.name, len(order)))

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
                         "warning": ratio >= BUDGET_WARNING_RATIO,
                         "exceeded": used >= limit}
        return out

    def _budget_exceeded(self, provider: CloudProvider) -> str | None:
        for kind, info in self.budget_for(provider).items():
            if info["exceeded"]:
                return (f"{provider.name}: budget giornaliero {kind} raggiunto "
                        f"({info['used']:.0f}/{info['limit']:.0f})")
        return None

    def status(self) -> dict:
        usage = {u["provider"]: u for u in self.quota.today()}
        cooldowns = self.quota.active_cooldowns()
        providers, warnings = [], []
        for p in self.providers:
            budget = self.budget_for(p)
            for kind, info in budget.items():
                if info["warning"]:
                    warnings.append(
                        f"{p.name}: budget {kind} al {info['ratio'] * 100:.0f}% "
                        f"({info['used']:.0f}/{info['limit']:.0f})")
            providers.append({
                "name": p.name,
                "configured": p.configured(),
                "enabled": p.enabled(),
                "opt_in_env": p.opt_in_env,
                "free_note": p.free_note,
                "privacy_note": p.privacy_note,
                "usage_today": usage.get(p.name),
                "budget": budget,
                "in_cooldown": p.name in cooldowns,
                "cooldown": cooldowns.get(p.name),
            })
        return {"providers": providers,
                "anti_charge": {
                    "policy": "budget zero: solo tier gratuiti, stop a quota, nessuna carta nei percorsi scelti",
                    "paid_providers_enabled": False,
                    "trial_or_anon_providers": sorted(TRIAL_OR_ANON_PROVIDERS),
                    "gemini_free_opt_in": _env_flag("JARVIS_ENABLE_GEMINI_FREE"),
                    "cohere_trial_opt_in": _env_flag("JARVIS_ENABLE_COHERE_TRIAL"),
                },
                "task_chains": TASK_CHAINS,
                "warnings": warnings,
                "local_accelerator_models": self.local.available_models(),
                "daily_neuron_budget": self.daily_neuron_budget,
                "honesty": "Nessuna GPU cloud gratuita illimitata: quote reali tracciate, rotazione e fallback dichiarati."}

    def _cooldown_seconds(self, exc: BaseException, code: int) -> float:
        hinted = retry_after_seconds(exc)
        if hinted is not None:
            return hinted
        override = _env_number("JARVIS_PROVIDER_COOLDOWN_SECONDS")
        if override is not None:
            return override
        return float(DEFAULT_COOLDOWN_SECONDS.get(code, 900))

    def chat(self, messages: list[dict], text: str, task: str = "conversation") -> dict:
        errors: list[str] = []
        attempted: list[str] = []
        for p in self.chain_for(task):
            if not p.enabled():
                errors.append(f"{p.name}: disattivato (opt-in {p.opt_in_env} non impostato)")
                continue
            if not p.configured():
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
            try:
                out = p.chat(messages, task)
            except Exception as exc:  # rotazione: un provider giù non blocca gli altri
                code = quota_status_code(exc)
                if code is not None:
                    seconds = self._cooldown_seconds(exc, code)
                    self.quota.set_cooldown(p.name, seconds, f"HTTP {code} quota")
                    errors.append(f"{p.name}: HTTP {code} quota esaurita, cooldown "
                                  f"{round(seconds)}s, passo al successivo")
                else:
                    errors.append(f"{p.name}: {exc}")
                continue
            usage = out.get("usage") or {}
            tokens = int(usage.get("total_tokens") or 0)
            # Stima prudente Neurons se il provider non la restituisce.
            neurons = float(usage.get("neurons") or
                            (tokens * 0.05 if p.name.startswith("cloudflare") else 0))
            self.quota.record(p.name, tokens, neurons)
            self.quota.clear_cooldown(p.name)
            return {**out, "source": "cloud", "task": task,
                    "attempted": attempted, "fallback_errors": errors}
        # Fallback: modello locale proprio (server cloud CPU o client PC), mai simulazione.
        local = self.local.chat(messages, text_for_route=text)
        if local.get("ok"):
            return {**local, "source": "llama.cpp-locale", "task": task,
                    "attempted": attempted, "fallback_errors": errors}
        cooldowns = self.quota.active_cooldowns()
        retry_in = min((c["retry_in_seconds"] for c in cooldowns.values()), default=None)
        return {"ok": False, "source": "none", "task": task, "attempted": attempted,
                "fallback_errors": errors,
                # Tutte le quote free sono finite/in cooldown e il locale non
                # risponde: suggerisci di accodare invece di perdere il compito.
                "queue_suggested": True,
                "retry_after_seconds": retry_in,
                "error": ("Quote gratuite esaurite o in cooldown su tutti i provider e "
                          "nessun modello locale disponibile, signore. Posso accodare il "
                          "compito e riprovare al reset delle quote, oppure attivi un altro "
                          "provider gratuito / scarichi un modello dalla sezione Modelli."),
                "local_error": local.get("error")}
