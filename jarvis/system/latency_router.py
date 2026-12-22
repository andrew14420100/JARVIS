"""Latenza, router e igiene conversazionale per JARVIS (stdlib pura).

Modulo isolato e testabile senza credenziali, rete o pagamenti. Non sostituisce
il ProviderRouter esistente: gli fornisce selezione per compito/latenza/quota,
deadline per canale, sanitizzazione delle risposte (testo e voce), streaming
per frasi verso il TTS, endpointing VAD/barge-in deterministici, cache TTS e
provenienza ambiente esplicita. I dettagli tecnici (provider, modello, quota,
percorsi, log) restano nei dizionari interni: verso Andrea passa solo
l'allowlist di ``public_payload`` e il testo sanitizzato, salvo richiesta
esplicita di dettagli tecnici (``explicit_technical=True``).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable, Iterable, Mapping, Optional

# --------------------------------------------------------------------------
# 1. Sanitizzazione conversazionale
# --------------------------------------------------------------------------

_THINK_BLOCK = re.compile(
    r"<(think|thinking|reasoning|analysis)\b[^>]*>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL)
_THINK_OPEN = re.compile(
    r"<(think|thinking|reasoning|analysis)\b[^>]*>.*\Z",
    re.IGNORECASE | re.DOTALL)
_THINK_STRAY = re.compile(r"</?(think|thinking|reasoning|analysis)\b[^>]*>",
                          re.IGNORECASE)
_SECRET = re.compile(
    r"(?i)\b(password|api[-_ ]?key|token|secret|seed|iban|cvv)\s*[:=]\s*\S+")
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{8,}")
_SK_KEY = re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b")
_WIN_PATH = re.compile(r"\b[A-Za-z]:\\(?:[^\s\\/:*?\"<>|]+\\)*[^\s\\/:*?\"<>|]*")
_UNIX_PATH = re.compile(
    r"(?<![\w/])/(?:home|Users|var|etc|opt|srv|root|tmp|usr|data)/[^\s)\"']*")
_TRACE_LINE = re.compile(
    r"^\s*(Traceback \(most recent call last\)|File \"[^\"]+\", line \d+.*|"
    r"[\w.]+(?:Error|Exception):.*|"
    r"\[(?:DEBUG|INFO|WARNING|ERROR|JARVIS|AUDIO)\].*)$")
_INTERNAL_PROVIDERS = (
    "groq-free", "cloudflare-workers-ai", "ovhcloud-ai-endpoints",
    "sambanova-free", "nvidia-nim", "openrouter-free", "huggingface-inference",
    "kilo-anon-trial", "cohere-trial", "gemini-free-optin", "llama.cpp-locale",
)
_INTERNAL_MARKERS = re.compile(
    r"(?i)\b(provider|cooldown|fallback_errors|quota (?:esaurita|del provider)|"
    r"budget giornaliero|rate.?limit|HTTP (?:429|402|403)|attempted|"
    r"modello usato|checkpoint|idempotency|stack ?trace|traceback)\b|"
    + "|".join(re.escape(p) for p in _INTERNAL_PROVIDERS))
_CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+")


@dataclass(frozen=True)
class Sanitized:
    text: str
    removed: tuple[str, ...] = ()  # categorie rimosse, solo per log interno


def sanitize_conversational(text: str, *, channel: str = "text",
                            explicit_technical: bool = False) -> Sanitized:
    """Testo sicuro da mostrare/pronunciare.

    Sempre rimossi: blocchi di ragionamento interno, segreti. Senza richiesta
    esplicita di dettagli tecnici rimossi anche percorsi assoluti, righe di
    log/traceback e frasi su provider/quota/cooldown/modello usato. A voce
    via anche markdown e blocchi di codice (non pronunciabili).
    """
    removed: list[str] = []
    out = str(text or "")
    for rx, label in ((_THINK_BLOCK, "think"), (_THINK_OPEN, "think"),
                      (_THINK_STRAY, "think")):
        out, n = rx.subn(" ", out)
        if n and label not in removed:
            removed.append(label)
    for rx in (_SECRET, _BEARER, _SK_KEY):
        out, n = rx.subn("[rimosso]", out)
        if n and "secret" not in removed:
            removed.append("secret")
    if channel == "voice":
        out, n = _CODE_FENCE.subn(" Il codice glielo mostro a schermo. ", out)
        if n:
            removed.append("code")
        out = _MD_LINK.sub(r"\1", out)
        out = re.sub(r"[*_`#>]+", "", out)
    lines = []
    for line in out.splitlines():
        if _TRACE_LINE.match(line):
            if "log" not in removed:
                removed.append("log")
            continue
        lines.append(line)
    out = " ".join(" ".join(lines).split())
    if not explicit_technical:
        out, n1 = _WIN_PATH.subn("il percorso interno", out)
        out, n2 = _UNIX_PATH.subn("il percorso interno", out)
        if n1 or n2:
            removed.append("path")
        kept = []
        for sentence in _SENTENCE_SPLIT.split(out):
            if sentence and _INTERNAL_MARKERS.search(sentence):
                if "internal" not in removed:
                    removed.append("internal")
                continue
            kept.append(sentence)
        out = " ".join(kept).strip()
        if not out and "internal" in removed:
            out = ("In questo momento non riesco a completare l'elaborazione, "
                   "signore: riprovo da solo appena possibile.")
    # «signore» al massimo una volta: le ripetizioni diventano vuote.
    seen = False

    def _once(m: re.Match) -> str:
        nonlocal seen
        if seen:
            return ""
        seen = True
        return m.group(0)

    out = re.sub(r"(?i),?\s*\bsignore\b", _once, out)
    out = re.sub(r"\s+([,.;:!?])", r"\1", out)
    out = re.sub(r"\(\s*\)", "", out)
    out = " ".join(out.split()).strip()
    out = re.sub(r",\s*([.!?])", r"\1", out)  # virgola orfana da rimozioni
    return Sanitized(out, tuple(removed))


class StreamingSanitizer:
    """Sanitizzazione incrementale: i blocchi think non trapelano mai,
    nemmeno se il tag arriva spezzato tra due chunk dello stream."""

    _OPEN_TAGS = ("<think>", "<thinking>", "<reasoning>", "<analysis>")

    def __init__(self, *, channel: str = "voice",
                 explicit_technical: bool = False):
        self.channel = channel
        self.explicit_technical = explicit_technical
        self._buf = ""
        self._in_think = False

    def _holdback(self, s: str) -> int:
        """Quanti caratteri finali tenere: possibile inizio di un tag think."""
        low = s.lower()
        for i in range(min(len(s), 12), 0, -1):
            tail = low[-i:]
            if any(tag.startswith(tail) for tag in self._OPEN_TAGS):
                return i
        return 0

    def feed(self, delta: str) -> str:
        self._buf += str(delta or "")
        out = []
        while self._buf:
            if self._in_think:
                m = re.search(r"</(think|thinking|reasoning|analysis)\s*>",
                              self._buf, re.IGNORECASE)
                if not m:
                    # Tieni solo una possibile coda del tag di chiusura.
                    self._buf = self._buf[-14:]
                    break
                self._buf = self._buf[m.end():]
                self._in_think = False
                continue
            m = re.search(r"<(think|thinking|reasoning|analysis)\b[^>]*>",
                          self._buf, re.IGNORECASE)
            if m:
                out.append(self._buf[:m.start()])
                self._buf = self._buf[m.end():]
                self._in_think = True
                continue
            hold = self._holdback(self._buf)
            if hold:
                out.append(self._buf[:-hold])
                self._buf = self._buf[-hold:]
                break
            out.append(self._buf)
            self._buf = ""
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self._in_think else self._buf
        self._buf, self._in_think = "", False
        return rest


_ABBREV = {"sig", "dott", "ing", "avv", "prof", "es", "ecc", "pag", "n",
           "art", "cap", "fig", "dr", "st"}


class SentenceEmitter:
    """Delta LLM -> frasi pronte per il TTS, appena complete.

    La prima frase esce anche a una clausola (virgola/punto e virgola) se è
    già abbastanza lunga: il primo audio non aspetta il punto finale.
    Decimali (4,99 / 3.14) e abbreviazioni (Sig., Dott.) non spezzano.
    Ogni frase emessa è sanitizzata a livello di frase.
    """

    def __init__(self, *, first_clause_min: int = 48, max_chars: int = 180,
                 explicit_technical: bool = False):
        self.first_clause_min = first_clause_min
        self.max_chars = max_chars
        self.explicit_technical = explicit_technical
        self._san = StreamingSanitizer(channel="voice",
                                       explicit_technical=explicit_technical)
        self._buf = ""
        self.emitted = 0

    def _boundary(self, s: str, final: bool) -> Optional[int]:
        for m in re.finditer(r"[.!?…](?=\s|$)|[,;:](?=\s)", s):
            end = m.end()
            head = s[:end].strip()
            ch = m.group(0)
            if ch == ".":
                prev = re.search(r"([A-Za-zÀ-ù]+|\d)$", s[:m.start()])
                word = prev.group(1).lower() if prev else ""
                nxt = s[end:end + 2]
                if word in _ABBREV or (word.isdigit() and nxt[:1].isdigit()):
                    continue
            if ch in ".!?…":
                if len(head) >= 8 or final:
                    return end
                continue
            # Clausola: solo per la prima frase o frasi troppo lunghe.
            if (self.emitted == 0 and len(head) >= self.first_clause_min) \
                    or len(head) >= self.max_chars:
                return end
        if len(s) >= self.max_chars:
            cut = s.rfind(" ", 0, self.max_chars)
            if cut >= 40:
                return cut
        return None

    def feed(self, delta: str) -> list[str]:
        self._buf += self._san.feed(delta)
        out: list[str] = []
        while True:
            idx = self._boundary(self._buf, final=False)
            if idx is None:
                break
            raw, self._buf = self._buf[:idx], self._buf[idx:].lstrip()
            clean = sanitize_conversational(
                raw, channel="voice",
                explicit_technical=self.explicit_technical).text
            if clean:
                out.append(clean)
                self.emitted += 1
        return out

    def flush(self) -> list[str]:
        self._buf += self._san.flush()
        raw, self._buf = self._buf, ""
        clean = sanitize_conversational(
            raw, channel="voice",
            explicit_technical=self.explicit_technical).text
        if clean:
            self.emitted += 1
            return [clean]
        return []


def parse_sse_delta(line: str) -> Optional[str]:
    """Riga SSE OpenAI-compatibile -> testo delta, o None.

    ``reasoning_content``/``reasoning`` vengono ignorati di proposito:
    il ragionamento interno non è risposta. ``[DONE]`` -> None.
    """
    s = (line or "").strip()
    if not s.startswith("data:"):
        return None
    payload = s[5:].strip()
    if not payload or payload == "[DONE]":
        return None
    try:
        data = json.loads(payload)
    except (ValueError, TypeError):
        return None
    try:
        delta = data["choices"][0].get("delta") or {}
    except (KeyError, IndexError, TypeError, AttributeError):
        return None
    content = delta.get("content")
    return content if isinstance(content, str) and content else None


# --------------------------------------------------------------------------
# 2. Selezione modello/provider per compito, latenza e quota
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class TaskProfile:
    task: str
    channel: str
    first_token_deadline_ms: int
    attempt_timeout_s: float
    max_tokens: int
    temperature: float
    max_attempts: int


_PROFILES: dict[tuple[str, str], TaskProfile] = {
    ("fast", "voice"): TaskProfile("fast", "voice", 1800, 6, 140, 0.5, 3),
    ("conversation", "voice"): TaskProfile("conversation", "voice", 2500, 8, 220, 0.5, 3),
    ("reasoning", "voice"): TaskProfile("reasoning", "voice", 4000, 15, 320, 0.4, 2),
    ("coding", "voice"): TaskProfile("coding", "voice", 5000, 20, 400, 0.2, 2),
    ("fast", "text"): TaskProfile("fast", "text", 3000, 10, 256, 0.5, 3),
    ("conversation", "text"): TaskProfile("conversation", "text", 6000, 20, 512, 0.5, 3),
    ("reasoning", "text"): TaskProfile("reasoning", "text", 15000, 60, 1200, 0.3, 2),
    ("coding", "text"): TaskProfile("coding", "text", 15000, 60, 1500, 0.2, 2),
    ("planning", "text"): TaskProfile("planning", "text", 15000, 60, 1200, 0.4, 2),
    ("research", "text"): TaskProfile("research", "text", 20000, 90, 1200, 0.4, 2),
    ("vision", "text"): TaskProfile("vision", "text", 10000, 45, 800, 0.3, 2),
}


def profile_for(task: str, channel: str = "text") -> TaskProfile:
    return _PROFILES.get((task, channel)) or _PROFILES.get(
        (task, "text")) or _PROFILES[("conversation", "text")]


@dataclass
class Candidate:
    """Un provider/modello candidabile. Solo dati interni, mai in chat."""
    name: str
    model: str = ""
    quality: float = 0.5            # 0..1 per il compito (dichiarata/misurata)
    privacy_tier: str = "standard"  # no_retention|eu|local|standard|trial
    configured: bool = True
    enabled: bool = True
    vision: bool = False
    local: bool = False
    cooldown_until: Optional[float] = None
    budget_ratio: float = 0.0       # quota giornaliera già consumata 0..1+
    p50_ms: Optional[float] = None
    p95_ms: Optional[float] = None
    success_rate: Optional[float] = None
    samples: int = 0
    chain_rank: int = 99            # ordine privacy/catena esistente


@dataclass(frozen=True)
class ScoredCandidate:
    candidate: Candidate
    score: float
    reasons: tuple[str, ...]        # spiegazione interna, mai conversazionale


_SENSITIVE_TIERS = {"no_retention", "eu", "local"}
_PRIVACY_BONUS = {"no_retention": 0.06, "eu": 0.05, "local": 0.07,
                  "standard": 0.0, "trial": -0.08}


def rank_candidates(candidates: Iterable[Candidate], *, task: str,
                    channel: str = "text", complexity: int = 1,
                    sensitive: bool = False, needs_vision: bool = False,
                    now: Optional[float] = None) -> list[ScoredCandidate]:
    """Ordina i candidati ammissibili; gli esclusi spariscono (motivo interno).

    Punteggio: qualità per compito, aderenza del p95 misurato alla deadline
    del canale, tasso di successo, margine di quota. Un provider quasi a
    fine quota viene risparmiato per i compiti complessi invece di bruciarlo
    su una chiacchiera. Senza campioni si usa un prior prudente, dichiarato.
    """
    now = time.time() if now is None else now
    prof = profile_for(task, channel)
    out: list[ScoredCandidate] = []
    for c in candidates:
        if not c.enabled or not c.configured:
            continue
        if sensitive and c.privacy_tier not in _SENSITIVE_TIERS:
            continue
        if needs_vision and not c.vision:
            continue
        if c.cooldown_until is not None and c.cooldown_until > now:
            continue
        if c.budget_ratio >= 1.0:
            continue
        reasons: list[str] = []
        # Compiti complessi: la qualità domina, il margine quota pesa poco
        # (è per loro che la quota scarsa è stata risparmiata).
        quality_weight = 0.45 + 0.08 * max(0, min(3, complexity) - 1)
        score = quality_weight * max(0.0, min(1.0, c.quality))
        reasons.append(f"qualita={c.quality:.2f}")
        p95 = c.p95_ms if c.p95_ms is not None else (
            900.0 if c.local else 3500.0)
        if c.p95_ms is None:
            reasons.append("p95=prior")
        ratio = p95 / max(1, prof.first_token_deadline_ms)
        latency_fit = 1.0 / (1.0 + ratio)
        score += 0.30 * latency_fit
        reasons.append(f"p95={p95:.0f}ms/deadline={prof.first_token_deadline_ms}ms")
        success = c.success_rate if c.success_rate is not None else 0.85
        # Pochi campioni: il successo osservato pesa poco (shrinkage).
        weight = c.samples / (c.samples + 8.0) if c.samples else 0.0
        score += 0.15 * (weight * success + (1 - weight) * 0.85)
        headroom = max(0.0, 1.0 - c.budget_ratio)
        score += (0.10 if complexity < 3 else 0.02) * headroom
        if c.budget_ratio >= 0.8 and complexity < 3:
            score -= 0.18
            reasons.append("quota quasi finita: riservato a compiti complessi")
        score += _PRIVACY_BONUS.get(c.privacy_tier, 0.0)
        score -= 0.001 * min(c.chain_rank, 50)
        out.append(ScoredCandidate(c, round(score, 6), tuple(reasons)))
    out.sort(key=lambda s: (-s.score, s.candidate.chain_rank, s.candidate.name))
    return out


@dataclass(frozen=True)
class AttemptPlan:
    task: str
    channel: str
    attempts: tuple[tuple[str, str, float], ...]  # (provider, modello, timeout s)
    first_token_deadline_ms: int
    max_tokens: int
    temperature: float
    hedge_after_ms: Optional[int]  # richiesta parallela: consuma quota doppia


def plan_attempts(candidates: Iterable[Candidate], *, task: str,
                  channel: str = "text", complexity: int = 1,
                  sensitive: bool = False, needs_vision: bool = False,
                  total_budget_s: Optional[float] = None,
                  allow_hedge: bool = False,
                  now: Optional[float] = None) -> AttemptPlan:
    """Piano sequenziale con timeout per tentativo che si stringono.

    Niente attese da 90 s a voce: ogni tentativo ha la deadline del profilo
    e il piano totale è limitato. L'hedging (seconda richiesta in parallelo)
    è proposto solo a voce, solo se il primo è storicamente lento oltre la
    deadline e il secondo ha margine di quota: costa quota doppia, va
    dichiarato e cancellato appena arriva il primo token utile.
    """
    prof = profile_for(task, channel)
    ranked = rank_candidates(candidates, task=task, channel=channel,
                             complexity=complexity, sensitive=sensitive,
                             needs_vision=needs_vision, now=now)
    budget = total_budget_s if total_budget_s is not None else (
        prof.attempt_timeout_s * prof.max_attempts)
    attempts: list[tuple[str, str, float]] = []
    remaining = float(budget)
    for scored in ranked[:prof.max_attempts]:
        if remaining < 1.0:
            break
        timeout = min(prof.attempt_timeout_s, remaining)
        attempts.append((scored.candidate.name, scored.candidate.model,
                         round(timeout, 2)))
        remaining -= timeout
    hedge: Optional[int] = None
    if allow_hedge and channel == "voice" and len(ranked) >= 2:
        first, second = ranked[0].candidate, ranked[1].candidate
        if (first.p95_ms or 0) > prof.first_token_deadline_ms \
                and second.budget_ratio < 0.8 and not sensitive:
            hedge = prof.first_token_deadline_ms
    return AttemptPlan(task, channel, tuple(attempts),
                       prof.first_token_deadline_ms, prof.max_tokens,
                       prof.temperature, hedge)


class HealthTracker:
    """EWMA latenza/successo + circuit breaker con sonda half-open.

    Sostituisce la media storica totale (che non dimentica mai) e il
    cooldown binario: dopo il cooldown passa UNA sonda; se riesce il
    circuito si chiude, se fallisce si riapre con backoff.
    """

    _COOLDOWN = {"quota": 900.0, "timeout": 120.0, "unreachable": 120.0,
                 "http_5xx": 90.0, "auth": 3600.0, "slow": 180.0}

    def __init__(self, *, alpha: float = 0.25,
                 clock: Callable[[], float] = time.monotonic):
        self.alpha = alpha
        self._clock = clock
        self._state: dict[str, dict] = {}

    def _get(self, name: str) -> dict:
        return self._state.setdefault(name, {
            "ewma_ms": None, "ewma_success": None, "samples": 0,
            "open_until": 0.0, "probe_in_flight": False, "fail_streak": 0})

    def record(self, name: str, *, ok: bool, latency_ms: float,
               error_kind: str = "", retry_after_s: Optional[float] = None) -> None:
        s = self._get(name)
        s["samples"] += 1
        a = self.alpha
        s["ewma_ms"] = latency_ms if s["ewma_ms"] is None else \
            (1 - a) * s["ewma_ms"] + a * latency_ms
        val = 1.0 if ok else 0.0
        s["ewma_success"] = val if s["ewma_success"] is None else \
            (1 - a) * s["ewma_success"] + a * val
        s["probe_in_flight"] = False
        if ok:
            s["fail_streak"] = 0
            s["open_until"] = 0.0
        else:
            s["fail_streak"] += 1
            base = retry_after_s if retry_after_s is not None else \
                self._COOLDOWN.get(error_kind, 60.0)
            backoff = min(4.0, 2.0 ** (s["fail_streak"] - 1))
            s["open_until"] = self._clock() + base * (backoff if retry_after_s is None else 1.0)

    def allow(self, name: str) -> bool:
        """True se utilizzabile; in half-open una sola sonda alla volta."""
        s = self._get(name)
        if self._clock() < s["open_until"]:
            return False
        if s["open_until"] and s["fail_streak"]:
            if s["probe_in_flight"]:
                return False
            s["probe_in_flight"] = True
        return True

    def snapshot(self, name: str) -> dict:
        s = self._get(name)
        return {"ewma_ms": None if s["ewma_ms"] is None else round(s["ewma_ms"], 1),
                "ewma_success": None if s["ewma_success"] is None
                else round(s["ewma_success"], 3),
                "samples": s["samples"],
                "circuit_open": self._clock() < s["open_until"]}


# --------------------------------------------------------------------------
# 3. VAD endpointing + barge-in deterministici (frame RMS, clock iniettato)
# --------------------------------------------------------------------------

_SUSPENDED = {"e", "ma", "perché", "perche", "che", "di", "a", "da", "in",
              "con", "su", "per", "tra", "fra", "il", "lo", "la", "un",
              "una", "non", "se", "quando", "come", "poi", "allora",
              "quindi", "però", "pero"}


@dataclass
class EndpointDetector:
    """Fine turno: silenzio breve, più lungo se la frase è sospesa.

    Soglia adattiva sul rumore di fondo (EWMA nei frame quieti), isteresi
    con 2 frame di conferma (anti click), parlato minimo e massimo.
    Restituisce eventi, non decide da solo la trascrizione.
    """
    silence_s: float = 0.42
    suspended_silence_s: float = 0.95
    min_speech_s: float = 0.25
    max_utterance_s: float = 45.0
    min_rms: float = 0.012
    noise_multiplier: float = 3.0
    confirm_frames: int = 2
    noise_floor: float = field(default=0.004, init=False)
    _speaking: bool = field(default=False, init=False)
    _speech_s: float = field(default=0.0, init=False)
    _silence_s: float = field(default=0.0, init=False)
    _loud_run: int = field(default=0, init=False)

    @property
    def threshold(self) -> float:
        return max(self.min_rms, self.noise_floor * self.noise_multiplier)

    def required_silence(self, partial_text: str = "") -> float:
        words = re.findall(r"[a-zà-ù']+", (partial_text or "").lower())
        if words and words[-1].strip("'") in _SUSPENDED:
            return self.suspended_silence_s
        return self.silence_s

    def feed(self, rms: float, frame_s: float,
             partial_text: str = "") -> Optional[str]:
        """-> 'started' | 'endpoint' | None"""
        loud = rms >= self.threshold
        if not self._speaking:
            if loud:
                self._loud_run += 1
                if self._loud_run >= self.confirm_frames:
                    self._speaking = True
                    self._speech_s = frame_s * self._loud_run
                    self._silence_s = 0.0
                    self._loud_run = 0
                    return "started"
            else:
                self._loud_run = 0
                self.noise_floor = 0.95 * self.noise_floor + 0.05 * rms
            return None
        if loud:
            self._speech_s += frame_s
            self._silence_s = 0.0
        else:
            self._silence_s += frame_s
        if self._speech_s >= self.max_utterance_s or (
                self._speech_s >= self.min_speech_s
                and self._silence_s >= self.required_silence(partial_text)):
            self._speaking = False
            self._speech_s = self._silence_s = 0.0
            return "endpoint"
        if self._silence_s >= self.suspended_silence_s \
                and self._speech_s < self.min_speech_s:
            self._speaking = False  # rumore breve: scartato, niente turno
            self._speech_s = self._silence_s = 0.0
            return "discarded"
        return None


@dataclass
class BargeInGate:
    """Interruzione mentre JARVIS parla: duck subito, stop solo verificato.

    'duck' dopo ~80 ms di voce (abbassa il volume, non taglia), 'accept'
    dopo 300 ms se non è eco delle casse e il livello supera il rumore,
    'reject' se è eco o un rumore breve. Il chiamante ferma TTS e stream
    LLM solo su 'accept', e scarta l'audio in coda (generazione).
    """
    duck_after_s: float = 0.08
    accept_after_s: float = 0.30
    max_echo_correlation: float = 0.82
    min_rms_over_noise: float = 2.5
    _voice_s: float = field(default=0.0, init=False)
    _ducked: bool = field(default=False, init=False)

    def feed(self, *, rms: float, noise_floor: float, echo_correlation: float,
             frame_s: float, jarvis_speaking: bool) -> str:
        if not jarvis_speaking:
            self._voice_s, self._ducked = 0.0, False
            return "idle"
        loud = rms >= max(0.0009, noise_floor * self.min_rms_over_noise)
        if not loud:
            self._voice_s, self._ducked = 0.0, False
            return "idle"
        if echo_correlation >= self.max_echo_correlation:
            self._voice_s, self._ducked = 0.0, False
            return "reject"
        self._voice_s += frame_s
        if self._voice_s >= self.accept_after_s:
            self._voice_s, self._ducked = 0.0, False
            return "accept"
        if self._voice_s >= self.duck_after_s and not self._ducked:
            self._ducked = True
            return "duck"
        return "verify"


# --------------------------------------------------------------------------
# 4. Cache TTS + coda frasi con prefetch e cancellazione per generazione
# --------------------------------------------------------------------------

class TTSCache:
    """LRU a byte per frasi sintetizzate (saluti, conferme, frasi frequenti)."""

    def __init__(self, *, max_bytes: int = 8 * 1024 * 1024):
        self.max_bytes = max_bytes
        self._items: "OrderedDict[str, bytes]" = OrderedDict()
        self._bytes = 0
        self.hits = self.misses = 0

    @staticmethod
    def key(text: str, voice: str, rate: float = 1.0) -> str:
        norm = " ".join(str(text or "").split()).casefold()
        return hashlib.sha256(f"{voice}\x00{rate:.2f}\x00{norm}".encode()).hexdigest()

    def get(self, text: str, voice: str, rate: float = 1.0) -> Optional[bytes]:
        k = self.key(text, voice, rate)
        audio = self._items.get(k)
        if audio is None:
            self.misses += 1
            return None
        self._items.move_to_end(k)
        self.hits += 1
        return audio

    def put(self, text: str, voice: str, audio: bytes, rate: float = 1.0) -> None:
        if not audio or len(audio) > self.max_bytes:
            return
        k = self.key(text, voice, rate)
        old = self._items.pop(k, None)
        if old:
            self._bytes -= len(old)
        self._items[k] = audio
        self._bytes += len(audio)
        while self._bytes > self.max_bytes and self._items:
            _, evicted = self._items.popitem(last=False)
            self._bytes -= len(evicted)


class SentenceSpeechQueue:
    """Frasi in coda: sintesi con cache, prefetch della successiva,
    cancellazione totale al barge-in tramite generazione.

    ``synthesize(text) -> bytes`` è iniettata (Piper/Edge/…): qui niente
    rete. Se durante la sintesi arriva ``cancel()``, l'audio prodotto è
    scartato perché appartiene a una generazione vecchia.
    """

    def __init__(self, synthesize: Callable[[str], bytes], *,
                 voice: str = "default", cache: Optional[TTSCache] = None):
        self._synthesize = synthesize
        self.voice = voice
        self.cache = cache or TTSCache()
        self._pending: list[str] = []
        self._prefetched: dict[str, bytes] = {}
        self.generation = 0

    def enqueue(self, sentences: Iterable[str]) -> None:
        self._pending.extend(s for s in sentences if s and s.strip())

    def cancel(self) -> None:
        self.generation += 1
        self._pending.clear()
        self._prefetched.clear()

    @property
    def pending(self) -> int:
        return len(self._pending)

    def _audio_for(self, text: str) -> Optional[bytes]:
        if text in self._prefetched:
            return self._prefetched.pop(text)
        cached = self.cache.get(text, self.voice)
        if cached is not None:
            return cached
        gen = self.generation
        audio = self._synthesize(text)
        if gen != self.generation:
            return None  # barge-in durante la sintesi: audio vecchio
        if audio:
            self.cache.put(text, self.voice, audio)
        return audio

    def prefetch_next(self) -> bool:
        """Sintetizza in anticipo la prossima frase mentre suona la corrente."""
        if not self._pending:
            return False
        text = self._pending[0]
        if text in self._prefetched:
            return True
        audio = self._audio_for(text)
        if audio is None:
            return False
        self._prefetched[text] = audio
        return True

    def next_audio(self) -> Optional[tuple[str, bytes]]:
        if not self._pending:
            return None
        text = self._pending.pop(0)
        audio = self._audio_for(text)
        if audio is None:
            return None
        return text, audio


# --------------------------------------------------------------------------
# 5. Cache risposte: volatilità dichiarata, chiave senza provider
# --------------------------------------------------------------------------

_VOLATILE = re.compile(
    r"(?i)\b(oggi|domani|ieri|adesso|ora|stasera|mio|mia|ricordi|abbiamo|"
    r"scadenza|progetto|computer|pc|sistema|stato|meteo|notizie|prezzo|"
    r"quanto costa|che ore|fai|apri|crea|scrivi|manda|ricorda)\b")


def answer_cache_policy(text: str) -> tuple[bool, int, str]:
    """(cacheabile, ttl_s, motivo). Mai personale/temporale/comandi."""
    t = " ".join(str(text or "").split())
    if not t or len(t) > 160 or len(t.split()) > 25:
        return False, 0, "troppo lunga"
    if _VOLATILE.search(t):
        return False, 0, "riferimento temporale/personale/comando"
    if not (t.endswith("?") or re.match(
            r"(?i)^(che cos|cos'|cosa|chi|come|dove|quando|perché|quale|quanto)\b", t)):
        return False, 0, "non è una domanda fattuale breve"
    return True, 7 * 24 * 3600, "fattuale breve stabile"


def answer_cache_key(text: str, *, scope: str, persona_version: str,
                     locale: str = "it-IT") -> str:
    """La chiave NON contiene provider/modello: il failover non frammenta
    la cache; la provenienza resta nei metadati interni della riga."""
    norm = " ".join(str(text or "").casefold().split()).strip(" ?!.")
    return hashlib.sha256(
        f"{scope}\x00{persona_version}\x00{locale}\x00{norm}".encode()).hexdigest()


# --------------------------------------------------------------------------
# 6. Provenienza ambiente + payload pubblico (allowlist)
# --------------------------------------------------------------------------

_RUNTIME_ENVS = {"aws", "oracle", "pc", "dev", "test", "unknown"}
_ENV_LABEL = {"aws": "il server cloud AWS", "oracle": "il server Oracle",
              "pc": "il suo PC", "dev": "un ambiente di sviluppo",
              "test": "un ambiente di prova", "unknown": "un ambiente non dichiarato"}


@dataclass(frozen=True)
class RuntimeIdentity:
    """Dove gira JARVIS, dichiarato da env esplicita, mai dedotto da
    hostname/IP/percorsi. Senza dichiarazione: 'unknown', detto onestamente."""
    environment: str = "unknown"
    region: str = ""
    build: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "RuntimeIdentity":
        raw = str(env.get("JARVIS_RUNTIME_ENV", "")).strip().lower()
        environment = raw if raw in _RUNTIME_ENVS else "unknown"
        region = str(env.get("JARVIS_RUNTIME_REGION", "")).strip().lower()
        if not re.fullmatch(r"[a-z]{2}-[a-z]+-\d", region):
            region = ""
        build = str(env.get("JARVIS_BUILD_COMMIT", "")).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{7,40}", build):
            build = ""
        return cls(environment, region, build[:12])

    def internal_dict(self) -> dict:
        return {"environment": self.environment, "region": self.region,
                "build": self.build}

    def conversational_label(self) -> str:
        """Solo se Andrea chiede dove gira: mai spontaneamente in chat."""
        return _ENV_LABEL[self.environment]


_PUBLIC_KEYS = ("ok", "content", "thread_id", "cached", "degraded",
                "user_message", "retry_after_seconds", "queue_suggested",
                "suspended")


def public_payload(result: Mapping) -> dict:
    """Allowlist per API/UI/voce: provider, modello, tentativi, errori
    grezzi, budget, snapshot e scan restano interni. L'errore tecnico
    diventa il messaggio umano già presente o uno generico onesto."""
    out = {k: result[k] for k in _PUBLIC_KEYS if k in result}
    if not out.get("ok", True) and not out.get("user_message"):
        out["user_message"] = (
            "In questo momento non riesco a completare l'elaborazione, "
            "signore: riprovo da solo appena possibile.")
    if isinstance(out.get("content"), str):
        out["content"] = sanitize_conversational(out["content"]).text
    return out


# --------------------------------------------------------------------------
# 7. Misura stadi (wake/STT/primo token/prima frase/primo audio/interruzione)
# --------------------------------------------------------------------------

class StageTimer:
    """Campioni veri per stadio; senza campioni, None: mai numeri inventati."""

    def __init__(self, *, clock: Callable[[], float] = time.perf_counter):
        self._clock = clock
        self._marks: dict[str, float] = {}
        self._samples: dict[str, list[float]] = {}

    def mark(self, stage: str) -> None:
        self._marks[stage] = self._clock()

    def elapsed_ms(self, start: str, end: str) -> Optional[float]:
        if start not in self._marks or end not in self._marks:
            return None
        return round((self._marks[end] - self._marks[start]) * 1000.0, 1)

    def record(self, stage: str, ms: float) -> None:
        self._samples.setdefault(stage, []).append(float(ms))

    def summary(self) -> dict:
        out: dict[str, dict] = {}
        for stage, values in sorted(self._samples.items()):
            if not values:
                out[stage] = {"samples": 0, "median_ms": None, "p95_ms": None}
                continue
            ordered = sorted(values)
            pct = lambda p: ordered[min(len(ordered) - 1,
                                        max(0, math.ceil(p / 100 * len(ordered)) - 1))]
            out[stage] = {"samples": len(values),
                          "median_ms": round(pct(50), 1),
                          "p95_ms": round(pct(95), 1),
                          "last_ms": round(values[-1], 1)}
        return out
