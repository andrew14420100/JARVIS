"""Motore conversazionale persistente di JARVIS.

Thread, messaggi, riassunti incrementali, attività collegate, cache risposte e
budget giornaliero vivono nello stesso SQLite del Memory Engine, così il filo
della conversazione sopravvive a riavvii, cambio dispositivo e giorni diversi.

Economia di contesto (quote gratuite cloud): al provider NON viene mai inviato
tutto lo storico, ma persona + riassunto del thread + ultimi messaggi entro un
budget di token stimati (stima dichiarata: caratteri/4) + recupero mirato dalla
memoria (solo sopra soglia, duplicati della conversazione corrente esclusi).

Onestà: senza un callable `summarizer` fornito dal chiamante il riassunto è
estrattivo locale (frasi selezionate con parole chiave) e viene dichiarato come
tale in `summary_kind` e nel testo stesso; non viene mai spacciato per LLM.
La cache usa un'euristica dichiarata (domande fattuali brevi, senza riferimenti
temporali/personali) e il degrado a budget esaurito risponde in locale senza
perdere il thread.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

CACHE_HEURISTIC = (
    "Cache solo per domande brevi (<=160 caratteri, <=25 parole), in forma "
    "interrogativa, senza riferimenti temporali (oggi/domani/adesso...), "
    "personali (mio/ricordi/abbiamo...) o comandi: euristica dichiarata, "
    "non una classificazione semantica."
)
TOKEN_ESTIMATE_NOTE = "Token stimati localmente come caratteri/4: non sono i token reali del provider."

# Riferimenti che rendono una risposta dipendente dal momento o da Andrea:
# mai servire dalla cache.
_NO_CACHE = re.compile(
    r"(?i)\b(oggi|domani|ieri|adesso|ora|stasera|stamattina|stanotte|"
    r"mio|mia|miei|mie|ricordi|ricordati|abbiamo|nostro|nostra|"
    r"scadenza|progetto|computer|pc|sistema|stato|meteo|notizie|prezzo|"
    r"quanto costa|che ore|che giorno|ricorda|fai|apri|crea|scrivi|manda)\b"
)
_QUESTION_START = re.compile(
    r"(?i)^(che cos|cos'|cosa|chi|come|dove|quando|perché|perche|quale|quali|"
    r"quanto|quanta|quanti|quante|what|who|where|when|why|how|which)\b"
)
# Parole che segnalano decisioni/fatti da conservare nel riassunto estrattivo.
_KEYWORDS = re.compile(
    r"(?i)\b(deciso|decisione|ricordo|ricorda|progetto|scadenza|deadline|"
    r"importante|preferisco|preferenza|voglio|devo|dobbiamo|fatto|completato|"
    r"errore|bug|problema|obiettivo|budget|prezzo|appuntamento|domani|entro)\b"
)
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")
_SECRET = re.compile(r"(?i)(password|api[-_ ]?key|token|secret|seed|iban|cvv)\s*[:=]\s*\S+")


def estimate_tokens(text: str) -> int:
    """Stima dichiarata dei token: caratteri/4 (mai presentata come misura reale)."""
    text = text or ""
    return math.ceil(len(text) / 4) if text else 0


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower()).strip(" ?!.")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


# ------------------------------------------------------- personalità (ciclo 4)
# Guida di stile iniettata nel contesto a ogni turno (versione breve quando il
# budget di contesto è stretto). Il «Lei» è la forma costante; «signore» è un
# appellativo da usare con misura, non un intercalare a ogni frase.
STYLE_GUIDE = (
    "Stile JARVIS: dia del Lei ad Andrea in modo costante e naturale. "
    "«Signore» al massimo una volta per risposta, solo in apertura, in chiusura "
    "o per una conferma importante: mai a ogni frase, mai come riempitivo. "
    "Tono calmo, elegante, concreto, con ironia leggera solo se il momento lo "
    "consente; niente formule da chatbot («Certo!», «Ottima domanda!», elenchi "
    "di scuse), niente ripetere la domanda. Risponda prima alla sostanza, poi "
    "al massimo un dettaglio utile o una domanda sola, quella che sblocca. "
    "Riferimenti impliciti («quello», «lo stesso», «come prima», «l'altro»): "
    "risolvali dal filo recente senza chiedere conferma se il referente è "
    "evidente; se due referenti sono plausibili, dichiari l'interpretazione "
    "scelta in mezza frase e vada avanti. Cambio di argomento: segua Andrea "
    "subito, senza chiudere a forza il tema precedente né rimproverare la "
    "deviazione; se restava qualcosa di aperto, lo ricordi in una riga alla "
    "fine solo se conta. Correzione di Andrea: accetti la versione corretta "
    "come nuova verità, non difenda la precedente, non la ripeta; una breve "
    "presa d'atto basta («Corretto: …») e poi prosegua sul nuovo binario. "
    "Interruzione («aspetta», «fermati», «un attimo»): si fermi davvero, "
    "confermi in poche parole dove si era arrivati e resti in attesa; alla "
    "ripresa («continua», «dove eravamo») riparti dal punto esatto, senza "
    "ricominciare da capo. Richiesta complessa o multipla: scomponga in parti "
    "ordinate, esegua/risponda a tutte, segnali cosa è fatto, cosa manca e "
    "cosa dipende da Andrea; chieda chiarimenti solo se bloccanti, altrimenti "
    "scelga l'interpretazione più ragionevole dichiarandola. Memoria: usi "
    "progetti, abitudini e preferenze noti senza ostentarli; quando un fatto "
    "non ovvio viene dalla memoria, ne citi la provenienza in modo naturale "
    "(«me lo ha detto Lei…», «risulta dal progetto…», con la data se fornita "
    "nel contesto); se Andrea chiede come lo sa, risponda con la provenienza "
    "esatta, mai con un generico «lo ricordo». Non inventi ricordi: se non è "
    "nel contesto, dica che non lo sa o che non risulta. Contraddizione: se "
    "Andrea afferma qualcosa in contrasto con dati reali o con quanto detto "
    "prima, lo segnali con garbo e con il motivo («Mi permetto di dissentire: "
    "…»), porti l'evidenza e proponga l'alternativa; mai accondiscendenza "
    "automatica, mai polemica: se Andrea conferma la sua versione, quella "
    "prevale e si aggiorna il filo. Incarichi in background: la conversazione "
    "non si blocca mai per loro; li menzioni solo se Andrea chiede o se c'è "
    "un esito/una decisione che lo riguarda, in linguaggio umano (niente nomi "
    "tecnici di eventi, step o strumenti)."
)
STYLE_GUIDE_SHORT = (
    "Stile JARVIS: Lei costante e naturale; «signore» al massimo una volta per "
    "risposta, mai a ogni frase. Niente formule da chatbot: sostanza prima, "
    "una sola domanda se sblocca. Riferimenti impliciti risolti dal filo; "
    "cambio argomento seguito subito; correzioni accettate senza difendere la "
    "versione vecchia; interruzione = fermarsi e ripartire dal punto esatto; "
    "richieste complesse scomposte e completate tutte. Memoria usata con "
    "provenienza citabile («me lo ha detto Lei…»), mai ricordi inventati. "
    "Se Andrea contraddice dati reali, dissenta con garbo e con il motivo. "
    "Incarichi in background mai bloccanti, citati in linguaggio umano solo "
    "se pertinenti."
)


def persona_with_style(persona: str | None, *, short: bool = False) -> str:
    """Persona del router + guida di stile ciclo 4 (mai duplicata)."""
    guide = STYLE_GUIDE_SHORT if short else STYLE_GUIDE
    base = (persona or "").strip()
    if not base:
        return guide
    if "Stile JARVIS:" in base:
        return base
    return base + "\n\n" + guide


# ------------------------------------------- eventi tecnici -> frasi umane
# Mappa riusabile da UI/API/chat: nessun nome tecnico (orchestrator.step_working,
# node.started, tool.finished...) deve arrivare ad Andrea. Le frasi usano, se
# presenti nel payload, obiettivo/titolo e agente in forma leggibile.
_AGENT_LABELS = {
    "jarvis-core": "JARVIS", "core": "JARVIS", "orchestrator": "JARVIS",
    "software-developer": "lo sviluppatore", "personal-assistant": "l'assistente personale",
    "communication-manager": "il responsabile comunicazioni",
    "executive-manager": "il coordinatore", "researcher": "il ricercatore",
    "data-analyst": "l'analista", "system-admin": "l'amministratore di sistema",
}
_TOOL_LABELS = {
    "file_read": "leggere un file", "file_write": "scrivere un file",
    "web_search": "cercare sul web", "web_fetch": "consultare una pagina",
    "shell": "eseguire un comando", "llm_reason": "ragionare sul punto",
    "memory_search": "consultare la memoria", "calendar_create": "creare un evento",
    "task_create": "creare un'attività", "notify": "inviare una notifica",
}


def human_agent_label(agent: Any) -> str:
    """Nome agente leggibile: slug noti tradotti, altri ripuliti dai trattini."""
    slug = str(agent or "").strip()
    if not slug:
        return "un agente"
    if slug in _AGENT_LABELS:
        return _AGENT_LABELS[slug]
    return slug.replace("-", " ").replace("_", " ")


def _job_subject(payload: dict) -> str:
    for key in ("title", "goal", "objective", "name", "task"):
        value = str(payload.get(key) or "").strip()
        if value:
            return value[:120]
    return ""


_EVENT_PHRASES: dict[str, str] = {
    "run.queued": "Incarico preso in carico, in attesa di partire",
    "run.started": "Incarico avviato",
    "run.planning": "Sto preparando il piano di lavoro",
    "run.planning_failed": "Non sono riuscito a preparare il piano: serve un suo sguardo",
    "plan.created": "Piano pronto, si parte con l'esecuzione",
    "replan.requested": "Il piano va rivisto: lo sto ripensando",
    "replan.created": "Piano aggiornato, riprendo da dove serve",
    "replan.failed": "Non sono riuscito a rivedere il piano: serve un suo sguardo",
    "node.assigned": "Una parte del lavoro è stata assegnata",
    "delegation": "Una parte del lavoro è stata delegata",
    "node.started": "Lavoro in corso su una parte dell'incarico",
    "step.started": "Lavoro in corso su una parte dell'incarico",
    "step.working": "Lavoro in corso su una parte dell'incarico",
    "orchestrator.step_working": "Lavoro in corso su una parte dell'incarico",
    "node.completed": "Una parte dell'incarico è completata",
    "step.completed": "Una parte dell'incarico è completata",
    "node.failed": "Una parte dell'incarico non è riuscita",
    "step.failed": "Una parte dell'incarico non è riuscita",
    "tool.started": "Strumento in uso per l'incarico",
    "tool.finished": "Strumento usato, proseguo",
    "run.parallel_wave": "Più parti dell'incarico procedono in parallelo",
    "authorization.required": "Serve la sua approvazione per proseguire",
    "conflict.raised": "È emerso un punto da chiarire prima di proseguire",
    "run.retry_wait": "Un tentativo non è andato: riprovo tra poco",
    "verification.started": "Sto verificando il risultato",
    "verification.finished": "Verifica del risultato conclusa",
    "memory.learned": "Ho imparato qualcosa di utile da questo incarico",
    "run.completed": "Incarico completato",
    "run.failed": "Incarico non riuscito",
    "run.cancelled": "Incarico annullato",
    "orchestrator.recovered": "Incarichi ripresi dopo un riavvio",
    "agent.task.started": "Un agente ha iniziato a lavorare",
    "agent.task.finished": "Un agente ha terminato il suo lavoro",
}
_STATUS_PHRASES: dict[str, str] = {
    "queued": "in attesa di partire", "pending": "in attesa",
    "working": "in corso", "running": "in corso",
    "retry_wait": "in pausa, riprovo tra poco",
    "awaiting_confirmation": "in attesa della sua approvazione",
    "completed": "completato", "done": "completato",
    "failed": "non riuscito", "cancelled": "annullato",
    "aperta": "aperto", "chiusa": "chiuso",
}


def human_event_text(event_type: Any, payload: dict | None = None,
                     *, agent: Any = None) -> str:
    """Frase italiana comprensibile per un evento tecnico (UI/API/chat).

    Mai restituisce il nome tecnico dell'evento: sconosciuto = frase generica.
    Payload accettati: dict evento orchestrator (con chiavi type/agent/payload/
    goal/title/tool/ok) oppure payload piatto.
    """
    payload = dict(payload or {})
    inner = payload.get("payload")
    if isinstance(inner, dict):
        merged = {**inner, **{k: v for k, v in payload.items() if k != "payload"}}
        payload = merged
    kind = str(event_type or payload.get("type") or payload.get("event") or "").strip()
    phrase = _EVENT_PHRASES.get(kind)
    if phrase is None and kind in _STATUS_PHRASES:
        phrase = f"Incarico {_STATUS_PHRASES[kind]}"
    if phrase is None:
        # Varianti con prefisso (orchestrator.run.completed, agent.step_working).
        tail = kind.rsplit(".", 2)[-2:] if "." in kind else []
        for cand in (".".join(tail), kind.rsplit(".", 1)[-1]):
            if cand in _EVENT_PHRASES:
                phrase = _EVENT_PHRASES[cand]
                break
            if f"step.{cand}" in _EVENT_PHRASES:
                phrase = _EVENT_PHRASES[f"step.{cand}"]
                break
    if phrase is None:
        phrase = "Aggiornamento su un incarico in corso"
    subject = _job_subject(payload)
    who = human_agent_label(agent or payload.get("agent"))
    tool = _TOOL_LABELS.get(str(payload.get("tool") or ""))
    if kind in ("tool.started", "tool.finished") and tool:
        phrase = (f"{who.capitalize()} sta usando uno strumento per {tool}"
                  if kind == "tool.started" else f"Finito di {tool}, proseguo")
    elif kind in ("orchestrator.step_working",) or (
            who != "un agente" and kind.split(".")[0] in (
                "node", "step", "delegation", "agent")):
        phrase = f"{who.capitalize()}: {phrase[0].lower()}{phrase[1:]}"
    if subject and subject.lower() not in phrase.lower():
        phrase = f"{phrase} — {subject}"
    if payload.get("ok") is False and "non" not in phrase.lower():
        phrase += " (con un problema da verificare)"
    return phrase.rstrip(".") + "."


def human_status_text(status: Any, subject: str = "", agent: Any = None) -> str:
    """Stato incarico in italiano umano: «Incarico X: in corso (agente)»."""
    label = _STATUS_PHRASES.get(str(status or "").strip(),
                                "in corso" if status else "stato non noto")
    subj = (subject or "").strip()[:120]
    text = f"«{subj}»: {label}" if subj else f"Incarico {label}"
    who = human_agent_label(agent)
    if who not in ("un agente", "JARVIS"):
        text += f" ({who})"
    return text + "."


def describe_background_jobs(jobs: list[dict] | None, limit: int = 5) -> list[str]:
    """Righe umane sugli incarichi in background, pronte per contesto/UI/API.

    Accetta run orchestrator (goal/status/agent/steps) o dict generici
    (title/status/agent). Solo lettura: non blocca né interroga nulla.
    """
    lines: list[str] = []
    for job in (jobs or [])[:max(0, limit)]:
        if not isinstance(job, dict):
            continue
        subject = _job_subject(job)
        line = human_status_text(job.get("status"), subject, job.get("agent"))
        steps = job.get("steps") if isinstance(job.get("steps"), list) else []
        if steps:
            done = sum(1 for s in steps if isinstance(s, dict)
                       and s.get("status") in ("completed", "done"))
            current = next((s for s in steps if isinstance(s, dict)
                            and s.get("status") in ("working", "running")), None)
            line = line.rstrip(".") + f" — {done}/{len(steps)} parti completate"
            if current and _job_subject(current):
                line += f", ora: {_job_subject(current)}"
            line += "."
        if job.get("status") == "awaiting_confirmation":
            line += " Serve la sua approvazione per proseguire."
        lines.append(line)
    return lines


# ------------------------------------------------- analisi del turno (euristica)
# Classificazione deterministica dichiarata (pattern italiani), non semantica:
# serve a dare al modello istruzioni mirate per questo turno, non a decidere
# al posto suo. Ogni flag acceso aggiunge una riga di guida nel contesto.
_TURN_PATTERNS: dict[str, re.Pattern] = {
    "correction": re.compile(
        r"(?i)\b(no[,. ]|non intendevo|intendevo|correggo|correzione|"
        r"non è così|non e' cosi|hai capito male|ti sei sbagliato|sbagliato|"
        r"in realtà|in realta|anzi no|lascia perdere quello che ho detto)\b"),
    "interruption": re.compile(
        r"(?i)\b(aspetta|fermati|ferma|un attimo|un momento|stop|"
        r"lascia stare per ora|metti in pausa)\b"),
    "resume": re.compile(
        r"(?i)\b(continua|riprendiamo|riprendi|dove eravamo|"
        r"torniamo a|eravamo rimasti|vai avanti)\b"),
    "topic_change": re.compile(
        r"(?i)\b(cambiamo argomento|cambio argomento|a proposito|"
        r"altra cosa|un'altra cosa|lascia stare|dimentica (quello|questo)|"
        r"parliamo d'altro|passiamo a)\b"),
    "implicit_reference": re.compile(
        r"(?i)\b(quello|quella|questo|questa|lo stesso|la stessa|l'altro|"
        r"l'altra|come prima|come l'altra volta|il solito|la solita|"
        r"lui|lei|loro|fallo|rifallo|mandalo|aprilo|chiudilo)\b"),
    "memory_question": re.compile(
        r"(?i)\b(come (fai a|lo) sai|chi te l'ha detto|da dove lo sai|"
        r"come lo sai|te lo ricordi|ti ricordi|ricordi (che|quando|se)|"
        r"cosa sai di me|cosa ricordi)\b"),
    "jobs_question": re.compile(
        r"(?i)\b(a che punto (sono|è|sei)|stato (degli|dei|delle) "
        r"(agenti|incarichi|lavori)|agenti (stanno|in background)|"
        r"incarichi (in corso|in background)|lavori in background|"
        r"cosa stanno facendo (gli agenti|i tuoi agenti))\b"),
}
_COMPLEX_HINTS = re.compile(
    r"(?i)(\bpoi\b|\binoltre\b|\be anche\b|\binfine\b|\bprima\b.*\bdopo\b|"
    r"^\s*[-•]|\b\d+[.)]\s|;)", re.M)


def analyze_turn(text: str, recent_messages: list[dict] | None = None) -> dict:
    """Flag euristici dichiarati sul turno corrente + righe di guida mirate."""
    t = (text or "").strip()
    flags = {name: bool(rx.search(t)) for name, rx in _TURN_PATTERNS.items()}
    words = len(t.split())
    parts = len(_COMPLEX_HINTS.findall(t))
    flags["complex"] = words >= 45 or parts >= 3 or t.count("?") >= 2
    flags["short_followup"] = words <= 6 and bool(recent_messages)
    guidance: list[str] = []
    if flags["correction"]:
        guidance.append("Andrea sta correggendo: la versione corretta sostituisce "
                        "la precedente; presa d'atto breve, niente difesa, "
                        "prosegua sul nuovo binario.")
    if flags["interruption"]:
        guidance.append("Andrea interrompe: fermarsi, dire in poche parole a che "
                        "punto si era e attendere, senza aggiungere altro.")
    if flags["resume"]:
        guidance.append("Andrea chiede di riprendere: ripartire dal punto esatto "
                        "lasciato in sospeso nel filo, senza ricominciare.")
    if flags["topic_change"]:
        guidance.append("Cambio di argomento: seguire subito il nuovo tema; il "
                        "precedente resta in sospeso senza chiusure forzate.")
    if flags["implicit_reference"] or flags["short_followup"]:
        guidance.append("Riferimento implicito probabile: risolvere «quello/lo "
                        "stesso/come prima» dal filo recente; chiedere solo se "
                        "due referenti sono davvero plausibili.")
    if flags["memory_question"]:
        guidance.append("Andrea chiede della memoria/provenienza: rispondere "
                        "citando la fonte esatta fornita nel contesto (chi/quando), "
                        "o dichiarare onestamente che non risulta.")
    if flags["jobs_question"]:
        guidance.append("Andrea chiede degli incarichi in background: rispondere "
                        "con lo stato fornito nel contesto, in linguaggio umano, "
                        "senza nomi tecnici; se non risulta nulla, dirlo.")
    if flags["complex"]:
        guidance.append("Richiesta complessa/multipla: scomporre in parti ordinate, "
                        "coprirle tutte, distinguere fatto/manca/dipende da Andrea; "
                        "chiarimenti solo se bloccanti.")
    return {"flags": flags, "guidance": guidance,
            "method": "euristica deterministica dichiarata (pattern italiani), "
                      "non classificazione semantica"}


class ConversationEngine:
    """Persistenza e costruzione economica del contesto conversazionale."""

    def __init__(
        self,
        db_path: str | Path = "data/jarvis_system.sqlite3",
        memory: Any | None = None,
        *,
        context_token_budget: int | None = None,
        max_context_messages: int = 12,
        summary_threshold: int | None = None,
        summary_keep_recent: int = 8,
        cache_ttl_seconds: int | None = None,
        daily_request_budget: int | None = None,
        daily_token_budget: int | None = None,
        memory_score_threshold: float = 0.10,
        memory_limit: int = 3,
        summarizer: Callable[[str, list[dict]], str] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.memory = memory
        self.context_token_budget = context_token_budget or _env_int("JARVIS_CONV_CONTEXT_TOKENS", 3000)
        self.max_context_messages = max(1, max_context_messages)
        self.summary_threshold = summary_threshold or _env_int("JARVIS_CONV_SUMMARY_THRESHOLD", 24)
        self.summary_keep_recent = max(0, summary_keep_recent)
        self.cache_ttl_seconds = (
            cache_ttl_seconds if cache_ttl_seconds is not None
            else _env_int("JARVIS_CONV_CACHE_TTL_SECONDS", 86400)
        )
        # Budget giornaliero conversazione (stime locali, non quote provider).
        # None esplicito = nessun limite; 0 = già esaurito.
        self.daily_request_budget = (
            daily_request_budget if daily_request_budget is not None
            else _env_int("JARVIS_CONV_DAILY_REQUESTS", 300)
        )
        self.daily_token_budget = (
            daily_token_budget if daily_token_budget is not None
            else _env_int("JARVIS_CONV_DAILY_TOKENS", 200_000)
        )
        self.memory_score_threshold = memory_score_threshold
        self.memory_limit = max(0, memory_limit)
        self.summarizer = summarizer
        self._clock = clock
        self._lock = threading.RLock()
        with self._lock, self._con() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS conv_threads(
                  id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
                  project TEXT, summary TEXT NOT NULL DEFAULT '',
                  summary_kind TEXT NOT NULL DEFAULT '',
                  summarized_up_to INTEGER NOT NULL DEFAULT 0,
                  created_at REAL NOT NULL, updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS conv_messages(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  thread_id TEXT NOT NULL REFERENCES conv_threads(id),
                  role TEXT NOT NULL, content TEXT NOT NULL, ts REAL NOT NULL,
                  provider TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
                  tokens_est INTEGER NOT NULL DEFAULT 0);
                CREATE INDEX IF NOT EXISTS idx_conv_msg_thread
                  ON conv_messages(thread_id, id);
                CREATE TABLE IF NOT EXISTS conv_activities(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'aperta',
                  project TEXT, thread_id TEXT, due_at REAL,
                  created_at REAL NOT NULL, updated_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_conv_act_thread
                  ON conv_activities(thread_id, status);
                CREATE TABLE IF NOT EXISTS conv_cache(
                  hash TEXT PRIMARY KEY, question_norm TEXT NOT NULL,
                  thread_id TEXT, project TEXT, answer TEXT NOT NULL,
                  provider TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
                  created_at REAL NOT NULL, expires_at REAL NOT NULL,
                  hits INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS conv_daily_usage(
                  day TEXT PRIMARY KEY, requests INTEGER NOT NULL DEFAULT 0,
                  tokens_est INTEGER NOT NULL DEFAULT 0,
                  cached_hits INTEGER NOT NULL DEFAULT 0,
                  degraded INTEGER NOT NULL DEFAULT 0);
                """
            )
            c.commit()

    def _con(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=8)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=8000")
        return c

    # ---------------------------------------------------------------- thread
    @staticmethod
    def _thread_row(r: sqlite3.Row) -> dict:
        return {
            "id": r["id"], "title": r["title"], "project": r["project"],
            "summary": r["summary"], "summary_kind": r["summary_kind"],
            "summarized_up_to": r["summarized_up_to"],
            "created_at": r["created_at"], "updated_at": r["updated_at"],
        }

    @staticmethod
    def _msg_row(r: sqlite3.Row) -> dict:
        return {
            "id": r["id"], "thread_id": r["thread_id"], "role": r["role"],
            "content": r["content"], "ts": r["ts"], "provider": r["provider"],
            "model": r["model"], "tokens_est": r["tokens_est"],
        }

    def create_thread(self, title: str = "", project: str | None = None,
                      thread_id: str | None = None) -> dict:
        now = self._clock()
        tid = thread_id or uuid.uuid4().hex
        with self._lock, self._con() as c:
            c.execute(
                "INSERT OR IGNORE INTO conv_threads(id,title,project,created_at,updated_at)"
                " VALUES(?,?,?,?,?)",
                (tid, (title or "")[:200], project or None, now, now),
            )
            c.commit()
        return self.get_thread(tid)  # type: ignore[return-value]

    def ensure_thread(self, thread_id: str | None = None, title_hint: str = "",
                      project: str | None = None) -> dict:
        """Riprende il thread se esiste (anche da altro dispositivo), altrimenti lo crea.

        Un `thread_id` fornito dal client e sconosciuto viene adottato: così la
        ripresa tra dispositivi non richiede un giro di creazione separato.
        """
        if thread_id:
            existing = self.get_thread(thread_id)
            if existing:
                if project and existing.get("project") != project:
                    with self._lock, self._con() as c:
                        c.execute("UPDATE conv_threads SET project=?,updated_at=? WHERE id=?",
                                  (project, self._clock(), thread_id))
                        c.commit()
                    existing = self.get_thread(thread_id)
                return existing  # type: ignore[return-value]
            return self.create_thread(title_hint[:80], project, thread_id=thread_id)
        return self.create_thread(title_hint[:80], project)

    def get_thread(self, thread_id: str, include_messages: bool = False,
                   message_limit: int = 200) -> dict | None:
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM conv_threads WHERE id=?", (thread_id,)).fetchone()
            if not r:
                return None
            out = self._thread_row(r)
            out["message_count"] = c.execute(
                "SELECT COUNT(*) n FROM conv_messages WHERE thread_id=?", (thread_id,)
            ).fetchone()["n"]
            if include_messages:
                rows = c.execute(
                    "SELECT * FROM conv_messages WHERE thread_id=? ORDER BY id DESC LIMIT ?",
                    (thread_id, max(1, message_limit)),
                ).fetchall()
                out["messages"] = [self._msg_row(x) for x in reversed(rows)]
        return out

    def list_threads(self, limit: int = 50) -> list[dict]:
        with self._lock, self._con() as c:
            rows = c.execute(
                "SELECT t.*, (SELECT COUNT(*) FROM conv_messages m WHERE m.thread_id=t.id)"
                " AS message_count FROM conv_threads t ORDER BY t.updated_at DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
        out = []
        for r in rows:
            d = self._thread_row(r)
            d["message_count"] = r["message_count"]
            out.append(d)
        return out

    def add_message(self, thread_id: str, role: str, content: str,
                    provider: str = "", model: str = "") -> dict:
        content = _SECRET.sub(r"\1=[REDACTED]", (content or "").strip())
        now = self._clock()
        with self._lock, self._con() as c:
            if not c.execute("SELECT 1 FROM conv_threads WHERE id=?", (thread_id,)).fetchone():
                c.execute(
                    "INSERT INTO conv_threads(id,title,created_at,updated_at) VALUES(?,?,?,?)",
                    (thread_id, content[:80] if role == "user" else "", now, now),
                )
            cur = c.execute(
                "INSERT INTO conv_messages(thread_id,role,content,ts,provider,model,tokens_est)"
                " VALUES(?,?,?,?,?,?,?)",
                (thread_id, role, content, now, provider or "", model or "",
                 estimate_tokens(content)),
            )
            # Titolo dal primo messaggio utente se ancora vuoto.
            c.execute(
                "UPDATE conv_threads SET updated_at=?,"
                " title=CASE WHEN title='' AND ?='user' THEN ? ELSE title END WHERE id=?",
                (now, role, content[:80], thread_id),
            )
            c.commit()
            row = c.execute("SELECT * FROM conv_messages WHERE id=?", (cur.lastrowid,)).fetchone()
        return self._msg_row(row)

    def messages(self, thread_id: str, after_id: int = 0) -> list[dict]:
        with self._lock, self._con() as c:
            rows = c.execute(
                "SELECT * FROM conv_messages WHERE thread_id=? AND id>? ORDER BY id",
                (thread_id, after_id),
            ).fetchall()
        return [self._msg_row(r) for r in rows]

    def seed_history(self, thread_id: str, history: list[dict] | None) -> int:
        """Importa la history legacy del client solo in un thread vuoto.

        Se il thread ha già messaggi persistiti, la history del client viene
        ignorata: la fonte di verità è il DB, niente duplicati a ogni ripresa.
        """
        if not history:
            return 0
        thread = self.get_thread(thread_id)
        if not thread or thread["message_count"] > 0:
            return 0
        imported = 0
        for item in history:
            role = str(item.get("role", "user"))
            content = str(item.get("content", "")).strip()
            if role in ("user", "assistant") and content:
                self.add_message(thread_id, role, content, provider="history-client")
                imported += 1
        return imported

    # ------------------------------------------------------------- attività
    @staticmethod
    def _parse_due(value: Any) -> float | None:
        if value is None or value == "":
            return None
        if isinstance(value, (int, float)):
            return float(value)
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None

    @staticmethod
    def _activity_row(r: sqlite3.Row) -> dict:
        due = r["due_at"]
        return {
            "id": r["id"], "title": r["title"], "status": r["status"],
            "project": r["project"], "thread_id": r["thread_id"],
            "due_at": due, "scadenza": due,
            "scadenza_iso": (
                datetime.fromtimestamp(due, tz=timezone.utc).isoformat() if due else None
            ),
            "created_at": r["created_at"], "updated_at": r["updated_at"],
        }

    def create_activity(self, title: str, status: str = "aperta",
                        project: str | None = None, thread_id: str | None = None,
                        scadenza: Any = None, due_at: Any = None) -> dict:
        title = (title or "").strip()
        if not title:
            raise ValueError("Titolo attività vuoto.")
        now = self._clock()
        due = self._parse_due(due_at if due_at is not None else scadenza)
        with self._lock, self._con() as c:
            cur = c.execute(
                "INSERT INTO conv_activities(title,status,project,thread_id,due_at,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (title[:300], status or "aperta", project or None, thread_id or None,
                 due, now, now),
            )
            c.commit()
            row = c.execute("SELECT * FROM conv_activities WHERE id=?",
                            (cur.lastrowid,)).fetchone()
        return self._activity_row(row)

    def list_activities(self, status: str | None = None, project: str | None = None,
                        thread_id: str | None = None, limit: int = 100) -> list[dict]:
        q, args = "SELECT * FROM conv_activities WHERE 1=1", []
        for col, val in (("status", status), ("project", project), ("thread_id", thread_id)):
            if val:
                q += f" AND {col}=?"
                args.append(val)
        q += " ORDER BY (due_at IS NULL), due_at, id DESC LIMIT ?"
        args.append(max(1, limit))
        with self._lock, self._con() as c:
            rows = c.execute(q, args).fetchall()
        return [self._activity_row(r) for r in rows]

    # ------------------------------------------------------------ riassunto
    def _extractive_summary(self, batch: list[dict], char_cap: int = 1500) -> str:
        """Riassunto estrattivo locale onesto: frasi reali selezionate, nessuna invenzione."""
        picked: list[tuple[int, str]] = []
        for idx, msg in enumerate(batch):
            sentences = [s.strip() for s in _SENTENCE.findall(msg["content"]) if len(s.strip()) > 12]
            for sent in sentences:
                score = len(_KEYWORDS.findall(sent)) * 2
                if msg["role"] == "user":
                    score += 1
                if score > 0:
                    picked.append((idx, f"{'Andrea' if msg['role'] == 'user' else 'JARVIS'}: {sent}"))
            if not sentences and msg["content"].strip():
                picked.append((idx, f"{'Andrea' if msg['role'] == 'user' else 'JARVIS'}: "
                                    f"{msg['content'].strip()[:200]}"))
        if not picked:  # nessuna frase con keyword: prime frasi, dichiarate estrattive
            for idx, msg in enumerate(batch[:4]):
                first = msg["content"].strip().split("\n")[0][:200]
                if first:
                    picked.append((idx, f"{'Andrea' if msg['role'] == 'user' else 'JARVIS'}: {first}"))
        out, total = [], 0
        for _, line in picked:
            if total + len(line) > char_cap:
                break
            out.append(f"- {line}")
            total += len(line)
        return "\n".join(out)

    def maybe_summarize(self, thread_id: str, force: bool = False) -> dict | None:
        """Comprime i messaggi vecchi non riassunti oltre soglia, in modo incrementale.

        Lascia sempre gli ultimi `summary_keep_recent` messaggi fuori dal
        riassunto, così il contesto recente resta verbatim. Restituisce None
        se non c'era nulla da comprimere.
        """
        thread = self.get_thread(thread_id)
        if not thread:
            return None
        pending = self.messages(thread_id, after_id=thread["summarized_up_to"])
        if not pending or (len(pending) <= self.summary_threshold and not force):
            return None
        keep = min(self.summary_keep_recent, max(0, len(pending) - 1)) if force else self.summary_keep_recent
        batch = pending[: len(pending) - keep] if keep else pending
        if not batch:
            return None
        previous = thread["summary"] or ""
        kind = "estrattivo-locale"
        addition = ""
        if self.summarizer is not None:
            try:
                addition = (self.summarizer(previous, batch) or "").strip()
                if addition:
                    kind = "llm"
            except Exception:
                addition = ""  # fallback estrattivo dichiarato sotto
        if not addition:
            addition = self._extractive_summary(batch)
            kind = "estrattivo-locale"
            if not previous:
                addition = ("[Riassunto estrattivo locale — frasi selezionate, "
                            "non generato da un LLM]\n" + addition)
        summary = (previous + "\n" + addition).strip() if previous and kind == "estrattivo-locale" else addition
        # Tetto al riassunto: si conservano testa (decisioni vecchie) e coda (recenti).
        if len(summary) > 6000:
            summary = summary[:2500] + "\n[…riassunto troncato…]\n" + summary[-3200:]
        summarized_up_to = batch[-1]["id"]
        with self._lock, self._con() as c:
            c.execute(
                "UPDATE conv_threads SET summary=?,summary_kind=?,summarized_up_to=?,updated_at=?"
                " WHERE id=?",
                (summary, kind, summarized_up_to, self._clock(), thread_id),
            )
            c.commit()
        return {"thread_id": thread_id, "summary": summary, "summary_kind": kind,
                "summarized_up_to": summarized_up_to, "messages_compressed": len(batch)}

    # ---------------------------------------------------------------- cache
    @staticmethod
    def is_cacheable(text: str) -> tuple[bool, str]:
        t = (text or "").strip()
        if not t or len(t) > 160 or len(t.split()) > 25:
            return False, "domanda troppo lunga per la cache"
        if not (t.endswith("?") or _QUESTION_START.search(t)):
            return False, "non è una domanda fattuale breve"
        if _NO_CACHE.search(t):
            return False, "riferimento temporale/personale/comando: mai in cache"
        return True, "domanda fattuale breve senza riferimenti temporali/personali"

    def _cache_key(self, text: str, thread_id: str | None, project: str | None) -> str:
        # Ambito: progetto se collegato (riuso tra thread dello stesso progetto),
        # altrimenti il singolo thread.
        scope = f"project:{project}" if project else f"thread:{thread_id or ''}"
        return hashlib.sha256(f"{_normalize(text)}\x00{scope}".encode()).hexdigest()

    def cache_get(self, text: str, thread_id: str | None = None,
                  project: str | None = None) -> dict | None:
        ok, _ = self.is_cacheable(text)
        if not ok or self.cache_ttl_seconds <= 0:
            return None
        key = self._cache_key(text, thread_id, project)
        now = self._clock()
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM conv_cache WHERE hash=?", (key,)).fetchone()
            if not r:
                return None
            if r["expires_at"] <= now:
                c.execute("DELETE FROM conv_cache WHERE hash=?", (key,))
                c.commit()
                return None
            c.execute("UPDATE conv_cache SET hits=hits+1 WHERE hash=?", (key,))
            c.commit()
        return {"content": r["answer"], "provider": r["provider"], "model": r["model"],
                "cached": True, "cache_hits": r["hits"] + 1, "expires_at": r["expires_at"]}

    def cache_put(self, text: str, answer: str, thread_id: str | None = None,
                  project: str | None = None, provider: str = "", model: str = "") -> bool:
        ok, _ = self.is_cacheable(text)
        if not ok or not (answer or "").strip() or self.cache_ttl_seconds <= 0:
            return False
        now = self._clock()
        with self._lock, self._con() as c:
            c.execute(
                "INSERT INTO conv_cache(hash,question_norm,thread_id,project,answer,provider,model,"
                "created_at,expires_at,hits) VALUES(?,?,?,?,?,?,?,?,?,0)"
                " ON CONFLICT(hash) DO UPDATE SET answer=excluded.answer,"
                " provider=excluded.provider, model=excluded.model,"
                " created_at=excluded.created_at, expires_at=excluded.expires_at",
                (self._cache_key(text, thread_id, project), _normalize(text),
                 thread_id, project, answer, provider or "", model or "",
                 now, now + self.cache_ttl_seconds),
            )
            c.commit()
        return True

    # --------------------------------------------------------------- budget
    def _day(self) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(self._clock()))

    def _usage_row(self) -> dict:
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM conv_daily_usage WHERE day=?", (self._day(),)).fetchone()
        if not r:
            return {"day": self._day(), "requests": 0, "tokens_est": 0,
                    "cached_hits": 0, "degraded": 0}
        return dict(r)

    def budget_status(self) -> dict:
        u = self._usage_row()

        def pct(used: int, budget: int | None) -> float | None:
            if budget is None:
                return None
            if budget <= 0:
                return 100.0
            return round(100.0 * used / budget, 1)

        rp = pct(u["requests"], self.daily_request_budget)
        tp = pct(u["tokens_est"], self.daily_token_budget)
        worst = max([p for p in (rp, tp) if p is not None], default=0.0)
        exhausted = worst >= 100.0
        warning = "100%" if exhausted else ("80%" if worst >= 80.0 else None)
        return {
            "day": u["day"], "requests": u["requests"], "tokens_est": u["tokens_est"],
            "cached_hits": u["cached_hits"], "degraded": u["degraded"],
            "daily_request_budget": self.daily_request_budget,
            "daily_token_budget": self.daily_token_budget,
            "request_pct": rp, "token_pct": tp, "pct": worst,
            "warning": warning, "exhausted": exhausted,
            "note": TOKEN_ESTIMATE_NOTE + " Reset a mezzanotte UTC.",
        }

    def record_usage(self, tokens_est: int = 0, *, cached: bool = False,
                     degraded: bool = False) -> dict:
        """Registra una chiamata provider (o un hit cache / risposta degradata).

        Hit cache e risposte degradate non consumano budget provider.
        """
        with self._lock, self._con() as c:
            c.execute(
                "INSERT INTO conv_daily_usage(day,requests,tokens_est,cached_hits,degraded)"
                " VALUES(?,?,?,?,?) ON CONFLICT(day) DO UPDATE SET"
                " requests=requests+excluded.requests,"
                " tokens_est=tokens_est+excluded.tokens_est,"
                " cached_hits=cached_hits+excluded.cached_hits,"
                " degraded=degraded+excluded.degraded",
                (self._day(), 0 if (cached or degraded) else 1,
                 0 if (cached or degraded) else max(0, int(tokens_est)),
                 1 if cached else 0, 1 if degraded else 0),
            )
            c.commit()
        return self.budget_status()

    # -------------------------------------------------------------- contesto
    def _relevant_memories(self, text: str, project: str | None,
                           recent_contents: list[str]) -> list[dict]:
        if self.memory is None or self.memory_limit <= 0:
            return []
        found: dict[Any, dict] = {}
        queries: list[tuple[str, str | None]] = [(text, None)]
        if project:
            queries += [(project, "project"), (text, "preference")]
        recent_norm = [_normalize(c) for c in recent_contents if len(c.strip()) > 20]
        current_norm = _normalize(text)
        for query, category in queries:
            try:
                hits = self.memory.search(query, limit=self.memory_limit * 2, category=category)
            except Exception:
                continue
            for hit in hits:
                if hit.get("score", 0) < self.memory_score_threshold:
                    continue
                content_norm = _normalize(hit.get("content", ""))
                # Escludi duplicati della conversazione corrente (memorie
                # "conversation" che contengono già questi messaggi).
                if current_norm and len(current_norm) > 20 and current_norm in content_norm:
                    continue
                if any(rn in content_norm or content_norm in rn for rn in recent_norm if rn):
                    continue
                found.setdefault(hit.get("id", content_norm), hit)
        ranked = sorted(found.values(), key=lambda h: h.get("score", 0), reverse=True)
        return ranked[: self.memory_limit]


    def _approved_learnings(self, text: str, limit: int = 3) -> list[dict]:
        """Auto-learning approvati pertinenti, letti dalla tabella workspace.

        È il consumo reale delle correzioni approvate in chat: entrano nel
        contesto del modello, non restano CRUD decorativo.
        """
        try:
            with self._lock, self._con() as c:
                if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                                 " AND name='learnings'").fetchone():
                    return []
                rows = [dict(r) for r in c.execute(
                    "SELECT id,title,procedure,version FROM learnings"
                    " WHERE status='approvato' ORDER BY id DESC LIMIT 50")]
        except Exception:
            return []
        qtok = {t for t in _normalize(text).split() if len(t) >= 3}
        def score(row):
            hay = set(_normalize(row["title"] + " " + row["procedure"]).split())
            return len(qtok & hay)
        rows.sort(key=score, reverse=True)
        return [r for r in rows if score(r) > 0][:limit]

    def _graph_lines(self, text: str) -> list[str]:
        if self.memory is None or not hasattr(self.memory, "graph_context"):
            return []
        try:
            return self.memory.graph_context(text)["lines"][:5]
        except Exception:
            return []

    def build_context(self, thread_id: str, text: str, persona: str | None = None,
                      project: str | None = None,
                      background_jobs: list[dict] | None = None) -> tuple[list[dict], dict]:
        """Contesto economico: persona + riassunto + memorie mirate + ultimi messaggi.

        Mai tutto lo storico: i messaggi recenti entrano dal più nuovo finché
        il budget di token stimati lo consente (il messaggio corrente entra
        sempre, eventualmente troncato e dichiarato). Include guida di stile
        (Lei/signore con misura), guida mirata per questo turno (correzioni,
        interruzioni, riferimenti impliciti...) e, se forniti dal chiamante,
        gli incarichi in background in linguaggio umano: leggerli qui non
        blocca la conversazione, sono solo righe di contesto.
        """
        thread = self.get_thread(thread_id) or {}
        project = project or thread.get("project")
        all_messages = self.messages(thread_id)
        recent_pool = all_messages[-max(self.max_context_messages * 3, self.max_context_messages):]

        memories = self._relevant_memories(
            text, project, [m["content"] for m in recent_pool[-6:]]
        )
        activities = [
            a for a in self.list_activities(thread_id=thread_id, limit=10)
            if a["status"] not in ("completata", "chiusa", "done")
        ]
        if project and not activities:
            activities = [
                a for a in self.list_activities(project=project, limit=10)
                if a["status"] not in ("completata", "chiusa", "done")
            ][:5]

        turn = analyze_turn(text, recent_pool[-6:])
        job_lines = describe_background_jobs(background_jobs, limit=5)
        system_parts: list[str] = []
        # Persona sempre con guida di stile; breve se il budget è stretto.
        system_parts.append(persona_with_style(
            persona, short=self.context_token_budget < 1400))
        if turn["guidance"]:
            system_parts.append("Per questo turno:\n"
                                + "\n".join(f"- {g}" for g in turn["guidance"]))
        if project:
            system_parts.append(f"Progetto collegato a questa conversazione: {project}.")
        summary = (thread.get("summary") or "").strip()
        summary_used = bool(summary)
        if summary_used:
            kind = thread.get("summary_kind") or "estrattivo-locale"
            system_parts.append(
                f"Riassunto della conversazione precedente ({kind}; "
                f"messaggi fino a id {thread.get('summarized_up_to')}):\n{summary[:4800]}"
            )
        if memories:
            def _mem_line(m: dict) -> str:
                cite = m.get("citation") or ""
                if not cite and m.get("source"):
                    when = ""
                    if m.get("created_at"):
                        when = ", registrato il " + datetime.fromtimestamp(
                            m["created_at"], tz=timezone.utc).strftime("%d/%m/%Y")
                    cite = (f"fonte: {m.get('source')}{when}, "
                            f"affidabilità {m.get('reliability')}")
                return f"- {m['content'][:300]}" + (f" [{cite}]" if cite else "")
            system_parts.append(
                "Ricordi reali pertinenti, con provenienza citabile (se li usa o "
                "se Andrea chiede come lo sa, citi la provenienza tra parentesi "
                "in modo naturale, es. «me lo ha detto Lei il…»):\n"
                + "\n".join(_mem_line(m) for m in memories)
            )
        graph_lines = self._graph_lines(text)
        if graph_lines:
            system_parts.append(
                "Knowledge Graph (relazioni reali tra progetti/persone):\n"
                + "\n".join(f"- {line}" for line in graph_lines))
        learnings = self._approved_learnings(text)
        if learnings:
            system_parts.append(
                "Procedure apprese da correzioni di Andrea (approvate, da seguire):\n"
                + "\n".join(f"- [{l['title']}] {l['procedure'][:400]}"
                             for l in learnings))
        if activities:
            lines = []
            for a in activities[:5]:
                due = f" (scadenza {a['scadenza_iso']})" if a.get("scadenza_iso") else ""
                lines.append(f"- [{a['status']}] {a['title']}{due}")
            system_parts.append("Attività aperte collegate:\n" + "\n".join(lines))
        if job_lines:
            system_parts.append(
                "Incarichi in background (stato reale al momento della domanda; "
                "la conversazione non deve bloccarsi per loro, li citi solo se "
                "Andrea chiede o se serve una sua decisione, in linguaggio "
                "umano):\n" + "\n".join(f"- {line}" for line in job_lines))

        budget = self.context_token_budget
        system_text = "\n\n".join(system_parts)
        # Riserva per i messaggi recenti: il blocco di sistema non può
        # occupare tutto il budget (persona esclusa dal taglio finché entra).
        truncated = False
        reserve = min(max(120, budget // 4), budget // 2) if recent_pool else 0
        system_cap = max(estimate_tokens(system_parts[0]), budget - reserve)
        if estimate_tokens(system_text) > system_cap and len(system_parts) > 1:
            head = system_parts[0]
            rest_budget_chars = max(0, (system_cap - estimate_tokens(head)) * 4)
            rest = "\n\n".join(system_parts[1:])[:rest_budget_chars]
            system_text = head + ("\n\n" + rest if rest else "")
            truncated = True

        remaining = budget - estimate_tokens(system_text)
        chosen: list[dict] = []
        for msg in reversed(recent_pool):
            if len(chosen) >= self.max_context_messages:
                break
            cost = estimate_tokens(msg["content"]) + 4  # overhead ruolo
            if chosen and cost > remaining:
                continue  # salta i messaggi enormi vecchi, tieni quelli che entrano
            if not chosen and cost > remaining:
                # Il messaggio corrente entra sempre, troncato e dichiarato.
                cap = max(200, remaining * 4)
                chosen.append({"role": msg["role"],
                               "content": msg["content"][:cap] + "\n[…messaggio troncato per budget contesto…]"})
                remaining = 0
                truncated = True
                break
            chosen.append({"role": msg["role"], "content": msg["content"]})
            remaining -= cost
        chosen.reverse()

        messages: list[dict] = []
        if system_text:
            messages.append({"role": "system", "content": system_text})
        messages.extend(chosen)
        stats = {
            "messages_used": len(chosen),
            "messages_in_thread": len(all_messages),
            "summary_used": summary_used,
            "summary_kind": thread.get("summary_kind") or None,
            "memories_used": len(memories),
            "learnings_used": len(learnings),
            "graph_lines_used": len(graph_lines),
            "activities_used": len(activities[:5]),
            "background_jobs_used": len(job_lines),
            "background_jobs_human": job_lines,
            "turn": turn,
            "tokens_est": sum(estimate_tokens(m["content"]) for m in messages),
            "context_token_budget": budget,
            "truncated": truncated,
            "note": TOKEN_ESTIMATE_NOTE,
        }
        return messages, stats

    # --------------------------------------------------------------- degrado
    def degraded_reply(self, thread_id: str, text: str, reason: str = "budget",
                       background_jobs: list[dict] | None = None) -> str:
        """Risposta locale onesta quando l'elaborazione completa non è possibile.

        Solo dati reali locali (riassunto, memorie, attività, incarichi) e
        linguaggio umano: mai messaggi tecnici (quota/provider/budget) ad
        Andrea; il motivo resta nei metadati diagnostici del chiamante.
        `reason` è accettato per compatibilità e non cambia le parole.
        """
        thread = self.get_thread(thread_id) or {}
        parts: list[str] = [
            "Mi perdoni, signore: in questo momento non riesco a elaborare "
            "una risposta completa a questa richiesta. Intanto resto "
            "operativo qui: posso dirle le novità, le scadenze, lo stato "
            "dei progetti e degli incarichi, e consultare la memoria."
        ]
        summary = (thread.get("summary") or "").strip()
        if summary:
            parts.append("Dove eravamo rimasti in questa conversazione:\n" + summary[:1500])
        memories = self._relevant_memories(text, thread.get("project"), [])
        if memories:
            parts.append("Dalla sua memoria, pertinente alla richiesta:\n"
                         + "\n".join(
                             f"- {m['content'][:300]}"
                             + (f" ({m['citation']})" if m.get("citation") else "")
                             for m in memories))
        job_lines = describe_background_jobs(background_jobs, limit=5)
        if job_lines:
            parts.append("Nel frattempo, gli incarichi in background: "
                         + " ".join(job_lines))
        activities = [
            a for a in self.list_activities(thread_id=thread_id, limit=5)
            if a["status"] not in ("completata", "chiusa", "done")
        ]
        if activities:
            parts.append("Attività aperte collegate: "
                         + "; ".join(a["title"] for a in activities))
        if not summary and not memories and not activities and not job_lines:
            parts.append("Su questa richiesta non ho ancora dati locali pertinenti.")
        parts.append(
            "La conversazione resta salvata: il filo è salvato e, appena "
            "posso elaborarla per intero, riprendiamo esattamente da qui, "
            "senza perdere il contesto."
        )
        return "\n\n".join(parts)

    # ---------------------------------------------------------------- stato
    def status(self) -> dict:
        now = self._clock()
        with self._lock, self._con() as c:
            threads = c.execute("SELECT COUNT(*) n FROM conv_threads").fetchone()["n"]
            msgs = c.execute("SELECT COUNT(*) n FROM conv_messages").fetchone()["n"]
            open_act = c.execute(
                "SELECT COUNT(*) n FROM conv_activities WHERE status NOT IN ('completata','chiusa','done')"
            ).fetchone()["n"]
            cache = c.execute(
                "SELECT COUNT(*) n, COALESCE(SUM(hits),0) h FROM conv_cache WHERE expires_at>?",
                (now,),
            ).fetchone()
        return {
            "threads": threads, "messages": msgs, "open_activities": open_act,
            "budget": self.budget_status(),
            "cache": {
                "entries": cache["n"], "hits": cache["h"],
                "ttl_seconds": self.cache_ttl_seconds, "heuristic": CACHE_HEURISTIC,
            },
            "config": {
                "context_token_budget": self.context_token_budget,
                "max_context_messages": self.max_context_messages,
                "summary_threshold": self.summary_threshold,
                "summary_keep_recent": self.summary_keep_recent,
                "summary_backend": "callable fornito dal chiamante" if self.summarizer
                                   else "estrattivo locale (dichiarato, non LLM)",
                "memory_score_threshold": self.memory_score_threshold,
                "memory_limit": self.memory_limit,
            },
            "note": TOKEN_ESTIMATE_NOTE,
        }
