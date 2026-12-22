"""Orchestratore persistente JARVIS: run/step con checkpoint, lease, retry.

Un incarico è una `run` SQLite con nodi (`orch_steps`) di un piano DAG,
eseguiti tramite il ToolRegistry (17 tool, permessi/autonomia/conferme),
osservati e verificati. I nodi indipendenti girano in parallelo nella stessa
ondata; i nodi già completati non si rieseguono mai (checkpoint + chiavi di
idempotenza nei tool), quindi una run sopravvive al riavvio del processo: le
run `working` con lease scaduto tornano in coda (`recover_stale`) e riprendono
dal nodo giusto.

Pianificazione dinamica (terzo ciclo, `autonomy.py`): con un provider LLM
disponibile il piano è generato dal modello — suddivisione, agenti, tool,
dipendenze/parallelizzazione, criteri, rubric, autorizzazioni — e validato
contro schema JSON + permessi reali. Su fallimento di un tool o bocciatura
della verifica semantica (rubric + artefatti + giudice LLM se disponibile)
scatta il replanning LLM, senza rieseguire i nodi completati. Il planner
deterministico a regole dichiarate è il fallback SOLO quando l'LLM è assente,
ed è dichiarato (`planner: deterministico`); se l'LLM è presente ma il piano
resta invalido dopo le riparazioni, la run fallisce onestamente.

Eventi di run con seq monotono (`run_events`) per polling/SSE: incarichi,
deleghe, avanzamento, tool, risultati, errori, replanning, verifica.
Apprendimento: correzioni/preferenze/esiti in `AgentMemory` (provenienza,
consultabile/modificabile/eliminabile) + procedure approvate del workspace
(le loro direttive strutturate cambiano davvero il piano deterministico).
Personalità Lei/signore; conflitti con memoria/sicurezza dichiarati e
contraddetti con motivazione, mai eseguiti alla cieca.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .autonomy import (AgentMemory, DynamicPlanner, RunEventStore,
                       SemanticVerifier, checkpoint_from_steps, dag_waves,
                       resolve_templates, validate_plan)
from .tools import ToolRegistry

# Agente consigliato per tipo di passo (collaborazione/handoff tra agenti).
TOOL_AGENT = {
    "web_search": "research-agent", "web_fetch": "research-agent",
    "memory_search": "memory-manager", "memory_store": "memory-manager",
    "github_repo": "software-developer", "github_issues": "software-developer",
    "code_run": "software-developer", "file_write": "software-developer",
    "file_read": "software-developer", "task_create": "personal-assistant",
    "calendar_create": "personal-assistant", "notify": "communication-manager",
    "workspace_create": "executive-manager", "workspace_update": "executive-manager",
    "workspace_list": "executive-manager", "workspace_search": "executive-manager",
    "workspace_delete": "executive-manager",
}
RUN_STATUSES = ("queued", "working", "retry_wait", "awaiting_confirmation",
                "suspended", "completed", "failed", "cancelled")
# Terminale vero: awaiting_confirmation/suspended NON sono completati.
TERMINAL_RUN_STATUSES = ("completed", "failed", "cancelled")


# --------------------------------------------------------------- auto-learning
class LearningStore:
    """Auto-learning sopra la tabella `learnings` del Workspace (non modificato).

    Raccolta da correzioni/feedback, approvazione, iniezione in contesto,
    revert che riattiva la versione precedente (già approvata).
    """

    def __init__(self, workspace):
        self.workspace = workspace

    def capture_correction(self, correction: str, context: str = "",
                           approve: bool = False) -> dict:
        """Registra una correzione di Andrea come procedura proposta (o approvata)."""
        text = (correction or "").strip()
        if not text:
            raise ValueError("Correzione vuota.")
        title = ("Correzione: " + text[:80]).strip()
        procedure = text if not context else f"{text}\nContesto: {context[:500]}"
        item = self.workspace.add_learning(title, procedure,
                                           source="correzione/feedback Andrea")
        if approve:
            item = self.workspace.learning_action(item["id"], "approve")
        return item

    def approve(self, learning_id: int) -> dict | None:
        return self.workspace.learning_action(learning_id, "approve")

    def revise(self, learning_id: int, procedure: str, approve: bool = True) -> dict | None:
        item = self.workspace.learning_action(learning_id, "revise", procedure)
        if item and approve:
            item = self.workspace.learning_action(learning_id, "approve")
        return item

    def revert(self, learning_id: int) -> dict | None:
        """Torna alla versione precedente e la riattiva (status approvato)."""
        item = self.workspace.learning_action(learning_id, "revert")
        if item:
            item = self.workspace.learning_action(learning_id, "approve")
        return item

    def approved(self, query: str = "", limit: int = 5) -> list[dict]:
        """Procedure approvate pertinenti alla richiesta (overlap lessicale)."""
        rows = [l for l in self.workspace.learnings() if l["status"] == "approvato"]
        if query:
            qtok = {t for t in re.findall(r"[a-zà-ÿ0-9]{3,}", query.lower())}
            def score(l):
                hay = set(re.findall(r"[a-zà-ÿ0-9]{3,}",
                                     (l["title"] + " " + l["procedure"]).lower()))
                return len(qtok & hay)
            rows.sort(key=score, reverse=True)
            rows = [l for l in rows if score(l) > 0] or rows[:0]
        return rows[:limit]

    def context_block(self, query: str = "", limit: int = 5) -> str:
        rows = self.approved(query, limit)
        if not rows:
            return ""
        lines = [f"- [{l['title']}] {l['procedure'][:400]}" for l in rows]
        return ("Procedure apprese da correzioni di Andrea (approvate, da seguire):\n"
                + "\n".join(lines))

    def directives(self, query: str = "") -> dict[str, str]:
        """Direttive strutturate dalle procedure approvate pertinenti.

        Formati dichiarati: righe `chiave=valore` (note_title_prefix,
        task_priority, note_section) oppure la frase «prefisso [X]» riferita
        alle note. È così che una correzione cambia il piano in modo verificabile.
        """
        out: dict[str, str] = {}
        for l in self.approved(query, limit=10):
            for key, val in re.findall(
                    r"(?m)^\s*(note_title_prefix|task_priority|note_section)\s*=\s*(.+)$",
                    l["procedure"]):
                out.setdefault(key, val.strip())
            m = re.search(r"prefisso\s*\[([^\]]{1,40})\]", l["procedure"], re.I)
            if m and "note_title_prefix" not in out:
                out["note_title_prefix"] = f"[{m.group(1).strip()}] "
        return out


# ------------------------------------------------------------------- planner
def _tomorrow_at(hour: int = 9, minute: int = 0, now: float | None = None) -> float:
    base = datetime.fromtimestamp(now or time.time())
    target = (base + timedelta(days=1)).replace(hour=hour, minute=minute,
                                                second=0, microsecond=0)
    return target.timestamp()


def _parse_due(text: str, now: float) -> float | None:
    """Scadenze dichiarate: domani [alle HH:MM], oggi alle HH:MM, tra N giorni/ore."""
    low = text.lower()
    m = re.search(r"tra\s+(\d+)\s*(giorni|giorno|ore|ora|minuti|minuto)", low)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = n * (86400 if unit.startswith("giorn") else 3600 if unit.startswith("or") else 60)
        return now + delta
    hm = re.search(r"alle\s+(\d{1,2})[:.](\d{2})", low)
    hour, minute = (int(hm.group(1)), int(hm.group(2))) if hm else (9, 0)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        hour, minute = 9, 0  # ora invalida detta dall'utente: fallback dichiarato
    if "domani" in low:
        return _tomorrow_at(hour, minute, now)
    if "oggi" in low and hm:
        base = datetime.fromtimestamp(now).replace(hour=hour, minute=minute,
                                                    second=0, microsecond=0)
        return base.timestamp()
    return None


def deterministic_plan(goal: str, agent: str, directives: dict | None = None,
                       now: float | None = None) -> list[dict]:
    """Planner a regole dichiarate: segmenti separati da «poi»/«;» -> passi tool.

    Riconosce nota/attività/evento/file/memoria/ricerca web/fetch URL/GitHub/
    codice/notifica. Nessun pattern -> lista vuota (il chiamante dichiara
    l'esito, non inventa un piano).
    """
    now = now or time.time()
    directives = directives or {}
    segments = [s.strip(" .") for s in re.split(
        r"\s*;\s*|\s+e poi\s+|\s+poi\s+", goal.strip(), flags=re.I) if s.strip()]
    steps: list[dict] = []

    def add(tool: str, args: dict, why: str, step_agent: str | None = None):
        steps.append({"tool": tool, "args": args, "why": why,
                      "agent": step_agent or TOOL_AGENT.get(tool, agent)})

    for seg in segments:
        low = seg.lower()
        # delega esplicita: "delega a research-agent: cerca sul web X"
        step_agent = None
        m = re.match(r"(?:delega|assegna)\s+a\s+([\w-]+)\s*:\s*(.+)$", seg, re.I)
        if m:
            step_agent, seg, low = m.group(1), m.group(2).strip(), m.group(2).lower()
        url_m = re.search(r"https?://[^\s)]+", seg)
        gh_m = re.search(r"github(?:\.com)?[/ ]+([\w.-]+/[\w.-]+)", seg, re.I)
        code_m = re.search(r"```(?:python)?\s*(.*?)```", seg, re.S)
        if code_m or re.search(r"\b(esegui|calcola con python|run)\b.*\b(codice|python|test)\b", low):
            code = code_m.group(1).strip() if code_m else \
                seg.split(":", 1)[-1].strip()
            add("code_run", {"code": code}, "Esecuzione codice richiesta", step_agent)
        elif gh_m and ("issue" in low):
            add("github_issues", {"repo": gh_m.group(1)}, "Issue GitHub richieste", step_agent)
        elif gh_m:
            add("github_repo", {"repo": gh_m.group(1)}, "Repository GitHub richiesto", step_agent)
        elif url_m and re.search(r"\b(apri|leggi|fetch|scarica|controlla)\b", low):
            add("web_fetch", {"url": url_m.group(0)}, "Lettura pagina richiesta", step_agent)
        elif re.search(r"\b(cerca|ricerca|cerca sul web|googl)", low) and \
                not re.search(r"in memoria|nei ricordi|nel workspace", low):
            query = re.sub(r"(?i)^.*?\b(?:cerca|ricerca)(?:\s+sul web)?\s+", "", seg).strip()
            add("web_search", {"query": query or seg}, "Ricerca web richiesta", step_agent)
        elif re.search(r"\b(cerca|cosa ricordi|ricordi di)\b.*\b(memoria|ricordi)\b", low) or \
                low.startswith("cosa ricordi"):
            query = re.sub(r"(?i)^.*?\b(?:di|su)\s+", "", seg).strip() or seg
            add("memory_search", {"query": query}, "Recupero memoria richiesto", step_agent)
        elif re.match(r"(?i)(ricorda|memorizza|salva in memoria)\b", low):
            content = re.sub(r"(?i)^(ricorda|memorizza|salva in memoria)(?:\s+che)?\s+", "", seg)
            add("memory_store", {"content": content, "source": "agent"},
                "Memorizzazione richiesta", step_agent)
        elif re.search(r"\bnota\b", low) and re.search(r"\b(crea|scrivi|salva|aggiungi|prendi)\b", low) \
                and not re.search(r"\b(attività|attivita|compito|task|evento|appuntamento|promemoria)\b", low):
            title_m = re.search(r"[«\"']([^«\"']{2,120})[»\"']", seg)
            body_m = re.search(r"(?:contenuto|testo|con scritto|dicendo)\s*[:\-]?\s*(.+)$", seg, re.I)
            title = title_m.group(1) if title_m else \
                re.sub(r"(?i)^.*?\bnota\b\s*(?:dal titolo|intitolata)?\s*", "", seg).strip()[:120] \
                or "Nota JARVIS"
            if body_m and title_m is None:
                title = title.split(" con ")[0].strip() or "Nota JARVIS"
            prefix = directives.get("note_title_prefix", "")
            if prefix and not title.startswith(prefix.strip()):
                title = prefix + title
            add("workspace_create",
                {"section": directives.get("note_section", "note"), "title": title,
                 "body": (body_m.group(1).strip() if body_m else seg),
                 "status": "aperta"},
                "Nota richiesta" + (" (prefisso da auto-learning approvato)" if prefix else ""),
                step_agent)
        elif re.search(r"\b(evento|appuntamento|calendario|promemoria)\b", low) and \
                re.search(r"\b(crea|aggiungi|metti|segna|imposta|ricordami)\b", low):
            due = _parse_due(seg, now) or _tomorrow_at(9, 0, now)
            title = re.sub(r"(?i)^.*?\b(?:evento|appuntamento|promemoria)\b\s*(?:per|di)?\s*",
                           "", seg)
            title = re.sub(r"(?i)\b(domani|oggi)\b.*$", "", title).strip(" :") or seg[:120]
            add("calendar_create", {"title": title, "due": due, "body": seg},
                "Evento di calendario richiesto", step_agent)
        elif re.search(r"\b(attività|attivita|compito|task|todo)\b", low) and \
                re.search(r"\b(crea|aggiungi|segna|metti)\b", low):
            title = re.sub(r"(?i)^.*?\b(?:attività|attivita|compito|task)\b\s*(?:per|di)?\s*",
                           "", seg)
            title = re.sub(r"(?i)\bcon scadenza\b.*$", "", title).strip(" :") or seg[:120]
            meta = {}
            if directives.get("task_priority"):
                meta["priority"] = directives["task_priority"]
            add("task_create",
                {"title": title, "body": seg, "due": _parse_due(seg, now), "meta": meta},
                "Attività richiesta", step_agent)
        elif re.search(r"\bfile\b", low) and re.search(r"\b(scrivi|crea|salva)\b", low):
            name_m = re.search(r"([\w./-]+\.\w{1,8})", seg)
            body_m = re.search(r"(?:contenuto|con scritto|testo)\s*[:\-]?\s*(.+)$", seg, re.I)
            add("file_write",
                {"path": name_m.group(1) if name_m else "nota-agente.txt",
                 "content": body_m.group(1).strip() if body_m else seg},
                "File in sandbox richiesto", step_agent)
        elif re.search(r"\b(avvisami|notifica|avvisa|mandami un avviso)\b", low):
            body = re.sub(r"(?i)^.*?\b(?:avvisami|notifica|avvisa)\b\s*(?:che|di)?\s*", "", seg)
            add("notify", {"title": "Avviso JARVIS", "body": body or seg},
                "Avviso richiesto", step_agent)
        elif re.search(r"\b(cerca|trova)\b.*\bworkspace\b", low):
            query = re.sub(r"(?i)^.*?\b(?:cerca|trova)\b\s*", "", seg)
            query = re.sub(r"(?i)\s+nel workspace.*$", "", query).strip()
            add("workspace_search", {"query": query or seg},
                "Ricerca workspace richiesta", step_agent)
    return steps


def deterministic_plan_to_plan(goal: str, steps: list[dict]) -> dict:
    """Avvolge i passi a regole nel piano DAG dichiarato (fallback senza LLM)."""
    nodes, prev = [], None
    for i, s in enumerate(steps):
        nid = f"n{i + 1}"
        nodes.append({
            "id": nid, "title": s.get("why") or s["tool"], "agent": s["agent"],
            "kind": "reason" if s["tool"] == "llm_reason" else "tool",
            "tool": None if s["tool"] == "llm_reason" else s["tool"],
            "args": s.get("args") or {},
            "depends_on": [prev] if prev else [],
            "why": s.get("why") or "",
            "success_criteria": [f"Il passo {s['tool']} completa e l'artefatto "
                                 "prodotto è riletto/verificato."],
            "risk": "read", "needs_authorization": False})
        prev = nid
    return {"version": 1, "objective": goal,
            "interpretation": "Fallback deterministico a regole dichiarate: "
                              "nessun provider LLM disponibile.",
            "assumptions": [], "conflicts": [],
            "authorization": {"required": False, "reason": ""},
            "recovery": {"max_replans": 0,
                         "strategy": "Senza LLM: retry con backoff sui "
                                     "fallimenti ritentabili, poi esito onesto."},
            "nodes": nodes,
            "verification": {"pass_threshold": 0.7, "rubric": [{
                "id": "r1", "required": True, "weight": 1.0,
                "criterion": "Ogni passo richiesto completa e produce "
                             "l'artefatto atteso, verificato rileggendolo."}]}}


# -------------------------------------------------------------- orchestratore
class Orchestrator:
    """Run persistenti multi-agente con verifica, retry, lease e ripresa."""

    def __init__(self, db_path: str | Path, tools: ToolRegistry,
                 workspace=None, memory=None, security=None, events=None,
                 chat_fn: Callable | None = None,
                 llm_available_fn: Callable[[], bool] | None = None,
                 agent_profile_fn: Callable[[str], dict | None] | None = None,
                 notify_fn: Callable | None = None,
                 max_iterations: int = 12, retry_base_seconds: float = 2.0,
                 lease_seconds: float = 180.0, clock: Callable[[], float] = time.time,
                 max_replans: int = 2, agents_catalog_fn: Callable | None = None):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.tools, self.workspace, self.memory = tools, workspace, memory
        self.security, self.events = security, events
        self.chat_fn = chat_fn
        self.llm_available_fn = llm_available_fn or (lambda: False)
        self.agent_profile_fn = agent_profile_fn or (lambda slug: None)
        self.notify_fn = notify_fn
        self.max_iterations = max(1, max_iterations)
        self.retry_base = retry_base_seconds
        self.lease_seconds = lease_seconds
        self._clock = clock
        self._lock = threading.RLock()
        self.learnings = LearningStore(workspace) if workspace is not None else None
        self.max_replans = max(0, max_replans)
        self.agents_catalog_fn = agents_catalog_fn
        # Autonomia terzo ciclo: eventi run (seq), memoria agenti, planner/verifica.
        self.run_events = RunEventStore(self.path, clock=clock)
        self.agent_memory = AgentMemory(self.path, clock=clock)
        self.planner = DynamicPlanner(
            lambda m, g, t: self.chat_fn(m, g, t), tools,
            agents_fn=self._agents_catalog)
        self.verifier = SemanticVerifier(
            lambda m, g, t: self.chat_fn(m, g, t), lambda: self._llm_available())
        with self._lock, self._con() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS orch_runs(
              id TEXT PRIMARY KEY, goal TEXT NOT NULL, agent TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'queued', planner TEXT NOT NULL DEFAULT '',
              plan TEXT NOT NULL DEFAULT '[]', result TEXT, run_at REAL NOT NULL,
              attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 3,
              next_retry_at REAL, lease_owner TEXT NOT NULL DEFAULT '',
              lease_expires REAL, idempotency_key TEXT UNIQUE,
              confirmation TEXT NOT NULL DEFAULT '',
              created_at REAL NOT NULL, updated_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS orch_steps(
              id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
              idx INTEGER NOT NULL, agent TEXT NOT NULL, tool TEXT NOT NULL,
              args TEXT NOT NULL DEFAULT '{}', why TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
              result TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL,
              UNIQUE(run_id, idx));
            CREATE TABLE IF NOT EXISTS orch_messages(
              id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
              from_agent TEXT NOT NULL, to_agent TEXT NOT NULL,
              kind TEXT NOT NULL, body TEXT NOT NULL, created_at REAL NOT NULL,
              read_at REAL);
            CREATE TABLE IF NOT EXISTS orch_deliveries(
              run_id TEXT PRIMARY KEY, channel TEXT NOT NULL,
              detail TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL);
            """)
            # Colonne additive DAG (DB esistenti preservati).
            cols = {r[1] for r in c.execute("PRAGMA table_info(orch_steps)")}
            for col, ddl in [("node_id", "TEXT NOT NULL DEFAULT ''"),
                             ("kind", "TEXT NOT NULL DEFAULT 'tool'"),
                             ("depends_on", "TEXT NOT NULL DEFAULT '[]'"),
                             ("criteria", "TEXT NOT NULL DEFAULT '[]'"),
                             ("title", "TEXT NOT NULL DEFAULT ''")]:
                if col not in cols:
                    c.execute(f"ALTER TABLE orch_steps ADD COLUMN {col} {ddl}")
            c.commit()
        self.recover_stale()

    def _con(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=8)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=8000")
        return c

    def _now(self) -> float:
        return float(self._clock())

    def _publish(self, kind: str, payload: dict) -> None:
        if self.events is not None:
            try:
                self.events.publish(kind, payload, "orchestrator")
            except Exception:
                pass

    def _emit(self, run_id: str, type_: str, *, agent: str = "",
              node_id: str = "", payload: dict | None = None) -> dict:
        """Evento di run persistente con seq (polling/SSE) + EventBus."""
        ev = self.run_events.emit(run_id, type_, agent=agent, node_id=node_id,
                                  payload=payload or {})
        self._publish(type_, {"run": run_id, "seq": ev["seq"], "agent": agent,
                              "node_id": node_id, **(payload or {})})
        return ev

    def run_events_list(self, run_id: str, after_seq: int = 0,
                        limit: int = 200) -> dict:
        events = self.run_events.list(run_id, after_seq=after_seq, limit=limit)
        run = self.get_run(run_id, with_steps=False)
        return {"run_id": run_id, "events": events,
                "latest_seq": self.run_events.latest_seq(run_id),
                "run_status": run["status"] if run else "unknown"}

    def _agents_catalog(self) -> list[dict]:
        if self.agents_catalog_fn is not None:
            try:
                return self.agents_catalog_fn() or []
            except Exception:
                pass
        # Fallback: organigramma workspace + ruoli legacy noti ai permessi tool.
        out: list[dict] = []
        if self.workspace is not None:
            try:
                out.extend(self.workspace.agents())
            except Exception:
                pass
        seen = {a.get("slug") for a in out}
        from .tools import ROLE_TOOLS
        for slug in ROLE_TOOLS:
            if slug not in seen:
                out.append({"slug": slug, "role": slug, "tools": []})
        return out

    # -------------------------------------------------------------- submit
    def submit(self, agent: str, goal: str, run_at: float | None = None,
               idempotency_key: str | None = None, max_attempts: int = 3,
               confirmation_token: str = "") -> dict:
        """Accoda una run (idempotente se chiave fornita). Non esegue ancora."""
        goal = (goal or "").strip()
        if not goal:
            return {"ok": False, "error": {"code": "invalid_args",
                                           "message": "Obiettivo vuoto.", "retryable": False}}
        now = self._now()
        if run_at is None:
            # «esegui/pianifica domani» -> scheduling reale a domani 09:00.
            if re.search(r"(?i)\b(esegui|pianifica|programma|fallo)\b[^.]*\bdomani\b", goal):
                run_at = _tomorrow_at(9, 0, now)
            else:
                run_at = now
        run_id = uuid.uuid4().hex[:16]
        with self._lock, self._con() as c:
            if idempotency_key:
                existing = c.execute("SELECT id FROM orch_runs WHERE idempotency_key=?",
                                     (idempotency_key,)).fetchone()
                if existing:
                    return {"ok": True, "deduplicated": True,
                            "run": self.get_run(existing["id"])}
            c.execute("INSERT INTO orch_runs(id,goal,agent,run_at,max_attempts,"
                      "idempotency_key,confirmation,created_at,updated_at)"
                      " VALUES(?,?,?,?,?,?,?,?,?)",
                      (run_id, goal, agent, run_at, max(1, max_attempts),
                       idempotency_key, confirmation_token, now, now))
            c.commit()
        self._emit(run_id, "run.queued", agent=agent,
                   payload={"goal": goal[:300], "run_at": run_at})
        return {"ok": True, "run": self.get_run(run_id)}

    def get_run(self, run_id: str, with_steps: bool = True) -> dict | None:
        with self._lock, self._con() as c:
            r = c.execute("SELECT * FROM orch_runs WHERE id=?", (run_id,)).fetchone()
            if not r:
                return None
            out = dict(r)
            out["plan"] = json.loads(out["plan"] or "[]")
            out["result"] = json.loads(out["result"]) if out["result"] else None
            out.pop("confirmation", None)  # mai esporre token nelle letture
            if with_steps:
                out["steps"] = [self._step_dict(s) for s in c.execute(
                    "SELECT * FROM orch_steps WHERE run_id=? ORDER BY idx", (run_id,))]
                out["messages"] = [dict(m) for m in c.execute(
                    "SELECT * FROM orch_messages WHERE run_id=? ORDER BY id", (run_id,))]
        return out

    @staticmethod
    def _step_dict(r) -> dict:
        d = dict(r)
        d["args"] = json.loads(d["args"] or "{}")
        d["result"] = json.loads(d["result"]) if d["result"] else None
        d["depends_on"] = json.loads(d.get("depends_on") or "[]")
        d["criteria"] = json.loads(d.get("criteria") or "[]")
        d["node_id"] = d.get("node_id") or f"n{d['idx'] + 1}"
        return d

    def list_runs(self, limit: int = 50, status: str | None = None) -> list[dict]:
        q, args = "SELECT id FROM orch_runs", []
        if status:
            q += " WHERE status=?"; args.append(status)
        q += " ORDER BY created_at DESC LIMIT ?"; args.append(max(1, min(limit, 200)))
        with self._lock, self._con() as c:
            ids = [r["id"] for r in c.execute(q, args).fetchall()]
        return [self.get_run(i, with_steps=False) for i in ids]

    def status(self) -> dict:
        with self._lock, self._con() as c:
            by = {r["status"]: r["n"] for r in c.execute(
                "SELECT status, COUNT(*) n FROM orch_runs GROUP BY status")}
            deliveries = c.execute("SELECT COUNT(*) n FROM orch_deliveries").fetchone()["n"]
        return {"runs_by_status": by, "deliveries": deliveries,
                "completed": by.get("completed", 0),
                "awaiting_confirmation": by.get("awaiting_confirmation", 0),
                "suspended": by.get("suspended", 0),
                "planner": "llm dinamico (schema JSON validato, DAG, replanning, "
                           "verifica semantica) se provider disponibile; "
                           "deterministico dichiarato SOLO se LLM assente",
                "llm_available": bool(self._llm_available()),
                "max_replans": self.max_replans,
                "tools": len(self.tools.tools),
                "run_events_latest_seq": self.run_events.latest_seq(),
                "agent_memory": self.agent_memory.stats()}

    # ------------------------------------------------------- lease / ripresa
    def recover_stale(self) -> dict:
        """Run `working` con lease scaduto (crash/riavvio) tornano in coda."""
        now = self._now()
        with self._lock, self._con() as c:
            stale = [r["id"] for r in c.execute(
                "SELECT id FROM orch_runs WHERE status='working'"
                " AND (lease_expires IS NULL OR lease_expires<?)", (now,))]
            for rid in stale:
                c.execute("UPDATE orch_runs SET status='queued',lease_owner='',"
                          "lease_expires=NULL,updated_at=? WHERE id=?", (now, rid))
                c.execute("UPDATE orch_steps SET status='pending',updated_at=?"
                          " WHERE run_id=? AND status='working'", (now, rid))
            c.commit()
        if stale:
            self._publish("orchestrator.recovered", {"runs": stale})
        return {"recovered": stale, "count": len(stale)}

    def _claim(self, run_id: str, owner: str) -> bool:
        now = self._now()
        with self._lock, self._con() as c:
            cur = c.execute(
                "UPDATE orch_runs SET status='working',lease_owner=?,lease_expires=?,"
                "attempts=attempts+1,updated_at=? WHERE id=? AND status IN"
                " ('queued','retry_wait','suspended')"
                " AND run_at<=? AND (next_retry_at IS NULL OR next_retry_at<=?)"
                " AND (lease_expires IS NULL OR lease_expires<?)",
                (owner, now + self.lease_seconds, now, run_id, now, now, now))
            c.commit()
            return cur.rowcount > 0

    def _heartbeat(self, run_id: str, owner: str) -> None:
        with self._lock, self._con() as c:
            c.execute("UPDATE orch_runs SET lease_expires=?,updated_at=? WHERE id=?"
                      " AND lease_owner=?",
                      (self._now() + self.lease_seconds, self._now(), run_id, owner))
            c.commit()

    def _set_run(self, run_id: str, **fields) -> None:
        fields["updated_at"] = self._now()
        sql = ", ".join(f"{k}=?" for k in fields)
        with self._lock, self._con() as c:
            c.execute(f"UPDATE orch_runs SET {sql} WHERE id=?",
                      (*fields.values(), run_id))
            c.commit()

    def _message(self, run_id: str, frm: str, to: str, kind: str, body: str) -> None:
        with self._lock, self._con() as c:
            c.execute("INSERT INTO orch_messages(run_id,from_agent,to_agent,kind,body,"
                      "created_at) VALUES(?,?,?,?,?,?)",
                      (run_id, frm, to, kind, body[:4000], self._now()))
            c.commit()

    def messages_for(self, agent: str, unread_only: bool = False,
                     mark_read: bool = False) -> list[dict]:
        q = "SELECT * FROM orch_messages WHERE to_agent=?"
        if unread_only:
            q += " AND read_at IS NULL"
        q += " ORDER BY id DESC LIMIT 100"
        with self._lock, self._con() as c:
            rows = [dict(r) for r in c.execute(q, (agent,)).fetchall()]
            if mark_read and rows:
                c.execute("UPDATE orch_messages SET read_at=? WHERE to_agent=?"
                          " AND read_at IS NULL", (self._now(), agent))
                c.commit()
        return rows

    # ------------------------------------------------------------ pianificazione
    def _llm_available(self) -> bool:
        try:
            return bool(self.chat_fn and self.llm_available_fn())
        except Exception:
            return False

    def _context_for(self, agent: str, goal: str) -> str:
        parts = []
        profile = self.agent_profile_fn(agent) or {}
        if profile.get("instructions"):
            parts.append(f"Istruzioni agente {agent}: {profile['instructions'][:800]}")
        if profile.get("objectives"):
            parts.append(f"Obiettivi: {profile['objectives'][:400]}")
        if self.memory is not None:
            try:
                recall = self.memory.contextual_recall(goal, limit=4)
                for m in recall["memories"]:
                    parts.append(f"Ricordo (fonte {m.get('source')}, affidabilità "
                                 f"{m.get('reliability')}): {m['content'][:250]}")
                for line in recall["graph"]["lines"][:5]:
                    parts.append(f"Knowledge Graph: {line}")
            except Exception:
                pass
        if self.learnings is not None:
            block = self.learnings.context_block(goal)
            if block:
                parts.append(block)
        try:
            block = self.agent_memory.context_block(goal, agent=agent)
            if block:
                parts.append(block)
        except Exception:
            pass
        if self.memory is not None:
            try:
                pending = self.memory.contradictions("pending")
                if pending:
                    parts.append(
                        "Contraddizioni di memoria in attesa di decisione di "
                        f"Andrea: {len(pending)} (non usare i fatti contestati; "
                        "se l'obiettivo li tocca, dichiarare il conflitto).")
            except Exception:
                pass
        return "\n".join(parts)

    def learn(self, kind: str, content: str, *, agent: str = "",
              source: str = "andrea", context: str = "") -> dict:
        """Registra correzione/preferenza/procedura con provenienza."""
        item = self.agent_memory.add(
            kind, content, agent=agent, source=source,
            provenance={"via": "registrazione esplicita", "context": context[:500]},
            confidence=1.0 if source == "andrea" else 0.8)
        return item

    def plan_goal(self, agent: str, goal: str) -> dict:
        """Piano a secco (nessuna esecuzione): LLM dinamico o fallback dichiarato."""
        plan, planner, note, meta = self._plan(agent, goal)
        return {"ok": plan is not None, "planner": planner, "note": note,
                "plan": plan, **meta}

    def _plan(self, agent: str, goal: str):
        """(piano|None, planner, nota, meta). Deterministico SOLO senza LLM."""
        if self._llm_available():
            out = self.planner.plan(goal, agent, self._context_for(agent, goal))
            if out.get("ok"):
                return (out["plan"], "llm",
                        "Piano dinamico LLM validato contro schema, agenti e "
                        "permessi dei 17 tool.",
                        {"provider": out.get("provider", ""),
                         "model": out.get("model", ""),
                         "planner_attempts": out.get("attempts", 1)})
            if out.get("suspended"):
                return (None, "llm",
                        "In questo momento non riesco a elaborare l'incarico "
                        "per intero, signore: lo sospendo salvando il punto "
                        "esatto e lo riprendo in automatico appena possibile. "
                        "Non è completato né fallito.",
                        {"suspended": True, "queue_suggested": True,
                         "retry_after_seconds": out.get("retry_after_seconds"),
                         "planner_errors": out.get("errors") or [],
                         "planner_attempts": out.get("attempts", 1)})
            return (None, "llm",
                    "Mi permetta di contraddirLa, signore: il provider LLM è "
                    "disponibile ma non ha prodotto un piano valido nemmeno "
                    "dopo le riparazioni (" + "; ".join(out.get("errors") or [])
                    + "). Non ripiego su regole precodificate spacciandole per "
                      "ragionamento: riprovi o riformuli l'obiettivo.",
                    {"planner_errors": out.get("errors") or [],
                     "planner_attempts": out.get("attempts", 1)})
        directives = self.learnings.directives(goal) if self.learnings else {}
        steps = deterministic_plan(goal, agent, directives, now=self._now())
        if steps:
            plan = deterministic_plan_to_plan(goal, steps)
            # Validazione anche del fallback (autorizzazioni tool sensibili).
            checked, errors = validate_plan(
                plan, tool_catalog=self.tools.catalog(),
                allowed_tools_fn=lambda slug: self.tools.allowed_tools(
                    self.planner._profile(slug)),
                known_agents={a["slug"] for a in self._agents_catalog()} or None)
            if checked is not None:
                plan = checked
            return (plan, "deterministico",
                    "Fallback deterministico dichiarato: nessun provider LLM "
                    "disponibile, applico solo le regole operative esplicite.",
                    {})
        return (None, "deterministico",
                "Nessun pattern operativo riconosciuto e nessun provider LLM "
                "disponibile: non invento un piano, signore. Riformuli con "
                "un'azione concreta (nota/attività/evento/ricerca/file/GitHub) "
                "o configuri un provider.",
                {})

    # -------------------------------------------------------------- esecuzione
    def execute_run(self, run_id: str, confirmation_token: str = "") -> dict:
        """Esegue/riprende una run dovuta: pianifica, tool, osserva, verifica, corregge."""
        run = self.get_run(run_id, with_steps=False)
        if run is None:
            return {"ok": False, "error": {"code": "not_found",
                                           "message": f"Run {run_id} inesistente.",
                                           "retryable": False}}
        if run["status"] in TERMINAL_RUN_STATUSES:
            return {"ok": run["status"] == "completed", "run": self.get_run(run_id),
                    "already_finished": True,
                    "completed": run["status"] == "completed",
                    "awaiting_confirmation": False}
        if run["status"] == "awaiting_confirmation" and not confirmation_token:
            # Mai rieseguire né completare senza il sì di Andrea.
            return {"ok": False, "needs_confirmation": True,
                    "completed": False, "awaiting_confirmation": True,
                    "run": self.get_run(run_id),
                    "note": "In attesa della sua conferma, signore: "
                            "l'incarico non è completato."}
        if run["status"] == "suspended" and run.get("next_retry_at") \
                and run["next_retry_at"] > self._now() and not confirmation_token:
            return {"ok": False, "suspended": True, "completed": False,
                    "awaiting_confirmation": False,
                    "retry_after_seconds": round(run["next_retry_at"] - self._now()),
                    "run": self.get_run(run_id),
                    "note": "Incarico in attesa, signore: ripresa "
                            "automatica già pianificata."}
        if run["run_at"] > self._now():
            return {"ok": True, "run": self.get_run(run_id), "scheduled": True,
                    "completed": False, "awaiting_confirmation": False,
                    "note": "Run pianificata per il futuro: non eseguita ora."}
        owner = f"orch-{uuid.uuid4().hex[:8]}"
        if confirmation_token:
            self._set_run(run_id, confirmation=confirmation_token,
                          status="queued", next_retry_at=None)
        if not self._claim(run_id, owner):
            return {"ok": False, "run": self.get_run(run_id),
                    "error": {"code": "not_claimable",
                              "message": "Run non prendibile (lease attivo o retry futuro).",
                              "retryable": True}}
        try:
            return self._execute_claimed(run_id, owner)
        except Exception as exc:  # la run non resta mai appesa in working
            self._finish(run_id, False, {"ok": False, "error": str(exc)[:500]})
            return {"ok": False, "run": self.get_run(run_id)}

    # ------------------------------------------------- checkpoint / ripresa
    def checkpoint(self, run_id: str) -> dict | None:
        """Stato/contesto/piano/risultati checkpoint di una run (per API)."""
        run = self.get_run(run_id)
        if run is None:
            return None
        cp = checkpoint_from_steps(
            run["plan"] if isinstance(run["plan"], dict) else {}, run["steps"])
        return {"run_id": run_id, "status": run["status"], "goal": run["goal"],
                "agent": run["agent"], "planner": run.get("planner", ""),
                "attempts": run["attempts"], "next_retry_at": run.get("next_retry_at"),
                "completed": run["status"] == "completed",
                "awaiting_confirmation": run["status"] == "awaiting_confirmation",
                "suspended": run["status"] == "suspended",
                "context": {"goal": run["goal"], "agent": run["agent"]},
                **cp}

    def resume(self, run_id: str, confirmation_token: str = "") -> dict:
        """Ripresa idempotente: nodi completati mai rieseguiti; awaiting
        solo con token di conferma; suspended solo a quota tornata."""
        return self.execute_run(run_id, confirmation_token=confirmation_token)

    def incomplete_runs(self, limit: int = 50) -> dict:
        """Run non terminali, con awaiting/suspended separati dai completati."""
        with self._lock, self._con() as c:
            ids = [r["id"] for r in c.execute(
                "SELECT id FROM orch_runs WHERE status NOT IN"
                " ('completed','failed','cancelled')"
                " ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 200)),))]
        runs = [self.get_run(i, with_steps=False) for i in ids]
        return {"runs": runs, "count": len(runs),
                "awaiting_confirmation": [r for r in runs
                                          if r["status"] == "awaiting_confirmation"],
                "suspended": [r for r in runs if r["status"] == "suspended"],
                "completed": 0}

    # ------------------------------------------------------------ piano -> nodi
    def _insert_nodes(self, run_id: str, agent: str, nodes: list[dict],
                      start_idx: int) -> None:
        now = self._now()
        with self._lock, self._con() as c:
            for offset, node in enumerate(nodes):
                idx = start_idx + offset
                args = dict(node.get("args") or {})
                if node.get("tool") in ("workspace_create", "task_create",
                                        "calendar_create"):
                    meta = dict(args.get("meta") or {}) \
                        if isinstance(args.get("meta"), dict) else {}
                    meta.setdefault("idempotency_key", f"{run_id}:{node['id']}")
                    args["meta"] = meta
                c.execute(
                    "INSERT OR IGNORE INTO orch_steps(run_id,idx,agent,tool,args,"
                    "why,created_at,updated_at,node_id,kind,depends_on,criteria,"
                    "title) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, idx, node.get("agent") or agent,
                     node.get("tool") or "llm_reason",
                     json.dumps(args, ensure_ascii=False, default=str),
                     node.get("why", ""), now, now, node["id"],
                     node.get("kind", "tool"),
                     json.dumps(node.get("depends_on") or []),
                     json.dumps(node.get("success_criteria") or [],
                                ensure_ascii=False),
                     node.get("title", "")))
            c.commit()
        for node in nodes:
            self._emit(run_id, "node.assigned", agent=node.get("agent") or agent,
                       node_id=node["id"],
                       payload={"title": node.get("title", ""),
                                "tool": node.get("tool"),
                                "kind": node.get("kind", "tool"),
                                "depends_on": node.get("depends_on") or [],
                                "coordinator": agent,
                                "delegated": (node.get("agent") or agent) != agent})
            if (node.get("agent") or agent) != agent:
                self._message(run_id, agent, node["agent"], "handoff",
                              f"Ti delego il nodo {node['id']} "
                              f"({node.get('tool') or 'reason'}): "
                              f"{node.get('why') or node.get('title', '')}")
                self._emit(run_id, "delegation", agent=node["agent"],
                           node_id=node["id"],
                           payload={"from_agent": agent,
                                    "to_agent": node["agent"],
                                    "tool": node.get("tool")})

    def _execute_claimed(self, run_id: str, owner: str) -> dict:
        run = self.get_run(run_id)
        agent, goal = run["agent"], run["goal"]
        self._emit(run_id, "run.started", agent=agent,
                   payload={"attempt": run["attempts"] + 1})
        plan = run["plan"] if isinstance(run["plan"], dict) else {}
        if not run["steps"]:  # prima esecuzione: pianifica e checkpoint
            self._emit(run_id, "run.planning", agent=agent,
                       payload={"llm_available": bool(self._llm_available())})
            plan, planner, note, meta = self._plan(agent, goal)
            self._set_run(run_id, planner=planner,
                          plan=json.dumps(plan or {}, ensure_ascii=False))
            if not plan:
                result = {"ok": False, "planner": planner, "note": note,
                          "content": note, "verified": False, **meta}
                if meta.get("suspended"):
                    retry_in = float(meta.get("retry_after_seconds") if meta.get("retry_after_seconds") is not None else 900)
                    self._set_run(run_id, status="suspended", lease_owner="",
                                  lease_expires=None,
                                  next_retry_at=self._now() + retry_in,
                                  result=json.dumps(result, ensure_ascii=False))
                    self._emit(run_id, "run.suspended", agent=agent,
                               payload={"retry_after_seconds": retry_in,
                                        "reason": "quota/provider"})
                    return {"ok": False, "suspended": True, "completed": False,
                            "awaiting_confirmation": False,
                            "retry_after_seconds": retry_in,
                            "run": self.get_run(run_id)}
                self._emit(run_id, "run.planning_failed", agent=agent,
                           payload={"planner": planner, "note": note[:500]})
                self._finish(run_id, False, result)
                return {"ok": False, "run": self.get_run(run_id)}
            plan = {**plan, "_planner_note": note, **meta}
            self._set_run(run_id, plan=json.dumps(plan, ensure_ascii=False))
            for conflict in plan.get("conflicts") or []:
                self._emit(run_id, "conflict.raised", agent=agent,
                           payload=conflict)
            self._emit(run_id, "plan.created", agent=agent, payload={
                "planner": planner, "note": note,
                "nodes": [{"id": n["id"], "agent": n["agent"],
                           "tool": n.get("tool"),
                           "depends_on": n.get("depends_on") or []}
                          for n in plan["nodes"]],
                "waves": [[n["id"] for n in w]
                          for w in dag_waves(plan["nodes"], set())],
                "authorization": plan.get("authorization") or {},
                "conflicts": plan.get("conflicts") or []})
            self._insert_nodes(run_id, agent,
                               plan["nodes"][: self.max_iterations], 0)
            self._message(run_id, "jarvis-core", agent, "plan",
                          f"Piano ({planner}): " + "; ".join(
                              f"{n['agent']}:{n.get('tool') or 'reason'}"
                              for n in plan["nodes"]))
        with self._lock, self._con() as c:
            confirmation = c.execute(
                "SELECT confirmation FROM orch_runs WHERE id=?",
                (run_id,)).fetchone()["confirmation"]

        replans = 0
        max_replans = min(self.max_replans,
                          int((plan.get("recovery") or {}).get(
                              "max_replans", self.max_replans))) \
            if self._llm_available() else 0
        while True:
            steps = self.get_run(run_id)["steps"]
            # Nodi in attesa di conferma con token nuovo: tornano eseguibili.
            for s in steps:
                if s["status"] == "suspended":
                    with self._lock, self._con() as c:
                        c.execute("UPDATE orch_steps SET status='pending',"
                                  "updated_at=? WHERE id=?",
                                  (self._now(), s["id"]))
                        c.commit()
                    s["status"] = "pending"
                if s["status"] == "awaiting_confirmation" and confirmation:
                    with self._lock, self._con() as c:
                        c.execute("UPDATE orch_steps SET status='pending',"
                                  "updated_at=? WHERE id=?",
                                  (self._now(), s["id"]))
                        c.commit()
                    s["status"] = "pending"
            completed = {s["node_id"]: (s["result"] or {})
                         for s in steps if s["status"] == "completed"}
            active = [s for s in steps
                      if s["status"] in ("pending", "failed",
                                         "awaiting_confirmation")]
            # Un nodo failed di un giro precedente senza replan possibile:
            # retry_wait lo ripresenta; qui è già stato deciso dal giro prima.
            runnable_nodes = [{
                "id": s["node_id"], "depends_on": s["depends_on"],
                "_step": s} for s in active if s["status"] == "pending"]
            waves = dag_waves(runnable_nodes, set(completed))
            failure: dict | None = None
            for wave in waves:
                self._heartbeat(run_id, owner)
                wave_steps = [n["_step"] for n in wave]
                if len(wave_steps) > 1:
                    self._emit(run_id, "run.parallel_wave", agent=agent,
                               payload={"nodes": [s["node_id"]
                                                  for s in wave_steps]})
                with ThreadPoolExecutor(
                        max_workers=min(4, len(wave_steps)),
                        thread_name_prefix="jarvis-node") as pool:
                    outcomes = list(pool.map(
                        lambda s: self._execute_step(
                            run_id, run, s, confirmation, completed),
                        wave_steps))
                for step, outcome in zip(wave_steps, outcomes):
                    if outcome.get("suspended") or \
                            outcome.get("checkpoint_status") == "suspended":
                        retry_in = float(outcome.get("retry_after_seconds") if outcome.get("retry_after_seconds") is not None else 900)
                        self._set_run(
                            run_id, status="suspended", lease_owner="",
                            lease_expires=None,
                            next_retry_at=self._now() + retry_in,
                            result=json.dumps(
                                {"ok": False, "suspended": True,
                                 "retry_after_seconds": retry_in,
                                 "note": "Incarico in attesa, signore: "
                                         "ripresa automatica appena possibile, "
                                         "parti completate salvate."},
                                ensure_ascii=False))
                        self._emit(run_id, "run.suspended", agent=step["agent"],
                                   node_id=step["node_id"],
                                   payload={"retry_after_seconds": retry_in})
                        return {"ok": False, "suspended": True,
                                "completed": False,
                                "awaiting_confirmation": False,
                                "retry_after_seconds": retry_in,
                                "run": self.get_run(run_id)}
                    if outcome.get("needs_confirmation"):
                        self._set_run(
                            run_id, status="awaiting_confirmation",
                            lease_owner="", lease_expires=None,
                            result=json.dumps(
                                {"ok": False, "needs_confirmation": True,
                                 "confirmation": outcome.get("confirmation"),
                                 "note": "In attesa della sua conferma, "
                                         "signore: l'azione è sensibile e "
                                         "non la eseguo senza il suo sì."},
                                ensure_ascii=False))
                        self._emit(run_id, "authorization.required",
                                   agent=step["agent"],
                                   node_id=step["node_id"],
                                   payload={"tool": step["tool"]})
                        self._notify_approval(run_id, goal)
                        return {"ok": False, "needs_confirmation": True,
                                "completed": False,
                                "awaiting_confirmation": True,
                                "confirmation": outcome.get("confirmation"),
                                "run": self.get_run(run_id)}
                    if outcome.get("ok"):
                        completed[step["node_id"]] = outcome
                    elif failure is None:
                        failure = {"step": step, "outcome": outcome}
                if failure is not None:
                    break
            steps = self.get_run(run_id)["steps"]
            outcomes_all = [(s["result"] or {}) for s in steps
                            if s["status"] == "completed"]
            if failure is not None:
                step, outcome = failure["step"], failure["outcome"]
                err = outcome.get("error") or {}
                # Retry con backoff: solo fallback deterministico (senza LLM)
                # o quando il replanning è esaurito/disabilitato.
                if err.get("retryable") and step["attempts"] + 1 < run["max_attempts"] \
                        and (not self._llm_available() or replans >= max_replans):
                    backoff = min(300.0, self.retry_base
                                  * (2 ** step["attempts"]))
                    with self._lock, self._con() as c:
                        c.execute("UPDATE orch_steps SET status='pending',"
                                  "updated_at=? WHERE id=?",
                                  (self._now(), step["id"]))
                        c.commit()
                    self._set_run(run_id, status="retry_wait", lease_owner="",
                                  lease_expires=None,
                                  next_retry_at=self._now() + backoff,
                                  result=json.dumps(
                                      {"ok": False,
                                       "retry_in_seconds": backoff,
                                       "error": err}, ensure_ascii=False))
                    self._emit(run_id, "run.retry_wait", agent=step["agent"],
                               node_id=step["node_id"],
                               payload={"retry_in_seconds": backoff,
                                        "error": err})
                    return {"ok": False, "retry_wait": True,
                            "retry_in_seconds": backoff,
                            "run": self.get_run(run_id)}
                if replans < max_replans:
                    replans += 1
                    if self._try_replan(run_id, run, plan, steps, replans,
                                        {"failed_node": step["node_id"],
                                         "tool": step["tool"],
                                         "error": err,
                                         "outcome": outcome}):
                        plan = self.get_run(run_id, with_steps=False)["plan"]
                        continue
                result = {"ok": False,
                          "planner": self.get_run(run_id, with_steps=False)["planner"],
                          "steps": outcomes_all, "error": err,
                          "verified": False, "replans": replans,
                          "content": f"Mi dispiace, signore: il nodo "
                                     f"{step['node_id']} ({step['tool']}) è "
                                     f"fallito: {err.get('message', 'errore sconosciuto')}"}
                self._finish(run_id, False, result)
                return {"ok": False, "run": self.get_run(run_id)}

            if failure is None:
                awaiting = [s for s in steps
                            if s["status"] == "awaiting_confirmation"]
                if awaiting and not confirmation:
                    self._set_run(run_id, status="awaiting_confirmation",
                                  lease_owner="", lease_expires=None)
                    self._notify_approval(run_id, goal)
                    return {"ok": False, "needs_confirmation": True,
                            "completed": False, "awaiting_confirmation": True,
                            "run": self.get_run(run_id)}
                suspended_steps = [s for s in steps if s["status"] == "suspended"]
                if suspended_steps:
                    retry_in = 900.0
                    self._set_run(run_id, status="suspended", lease_owner="",
                                  lease_expires=None,
                                  next_retry_at=self._now() + retry_in)
                    return {"ok": False, "suspended": True, "completed": False,
                            "awaiting_confirmation": False,
                            "retry_after_seconds": retry_in,
                            "run": self.get_run(run_id)}
                leftover = [s for s in steps if s["status"] in
                            ("pending", "failed", "awaiting_confirmation")]
                if leftover:
                    s0 = leftover[0]
                    failure = {"step": s0, "outcome": s0["result"] or {
                        "ok": False, "error": {
                            "code": "blocked",
                            "message": "Nodo bloccato: dipendenza non completata.",
                            "retryable": False}}}
                    # rientra nel ramo failure al prossimo giro logico
                    steps = self.get_run(run_id)["steps"]
                    outcomes_all = [(x["result"] or {}) for x in steps
                                    if x["status"] == "completed"]
                    step, outcome = failure["step"], failure["outcome"]
                    err = outcome.get("error") or {}
                    if replans < max_replans:
                        replans += 1
                        if self._try_replan(run_id, run, plan, steps, replans,
                                            {"blocked_node": step["node_id"],
                                             "error": err}):
                            plan = self.get_run(run_id, with_steps=False)["plan"]
                            continue
                    result = {"ok": False,
                              "planner": self.get_run(run_id, with_steps=False)["planner"],
                              "steps": outcomes_all, "error": err,
                              "verified": False, "replans": replans,
                              "content": f"Mi dispiace, signore: il nodo "
                                         f"{step['node_id']} è bloccato: "
                                         f"{err.get('message', '')}"}
                    self._finish(run_id, False, result)
                    return {"ok": False, "run": self.get_run(run_id)}

            # Tutti i nodi attivi completati: verifica semantica rubric+criteri.
            node_outcomes = [{
                "node_id": s["node_id"], "title": s.get("title", ""),
                "agent": s["agent"], "tool": s["tool"],
                "criteria": s["criteria"], "outcome": s["result"] or {}}
                for s in steps if s["status"] == "completed"]
            self._emit(run_id, "verification.started", agent=agent,
                       payload={"nodes": [n["node_id"] for n in node_outcomes]})
            verification = self.verifier.verify(goal, plan, node_outcomes)
            self._emit(run_id, "verification.finished", agent=agent, payload={
                "passed": verification["passed"],
                "score": verification["score"], "judge": verification["judge"],
                "reasons": verification["reasons"]})
            if not verification["passed"]:
                if replans < max_replans:
                    replans += 1
                    if self._try_replan(
                            run_id, run, plan, steps, replans,
                            {"semantic_verification_failed": True,
                             "verification": verification}):
                        plan = self.get_run(run_id, with_steps=False)["plan"]
                        continue
                result = {"ok": False,
                          "planner": self.get_run(run_id, with_steps=False)["planner"],
                          "steps": outcomes_all, "verified": False,
                          "verification": verification, "replans": replans,
                          "content": "Mi permetta di contraddirLa, signore: "
                                     + verification["summary"]}
                self._finish(run_id, False, result)
                return {"ok": False, "run": self.get_run(run_id)}

            done_steps = [s for s in steps if s["status"] == "completed"]
            summary = self._summarize(goal, done_steps, outcomes_all)
            conflicts = plan.get("conflicts") or []
            if conflicts:
                summary = ("Mi permetta di contraddirLa, signore: "
                           + "; ".join(c["detail"] for c in conflicts)
                           + " — " + summary)
            result = {"ok": True,
                      "planner": self.get_run(run_id, with_steps=False)["planner"],
                      "steps": outcomes_all, "verified": True,
                      "verification": verification, "replans": replans,
                      "conflicts": conflicts, "content": summary}
            self._finish(run_id, True, result)
            return {"ok": True, "run": self.get_run(run_id)}

    def _try_replan(self, run_id: str, run: dict, plan: dict, steps: list[dict],
                    round_no: int, failure: dict) -> bool:
        """Replanning LLM: nodi nuovi di recupero, completati mai rieseguiti."""
        agent, goal = run["agent"], run["goal"]
        self._emit(run_id, "replan.requested", agent=agent,
                   payload={"round": round_no,
                            "failure": json.loads(json.dumps(
                                failure, default=str))})
        completed = [{"node_id": s["node_id"], "tool": s["tool"],
                      "agent": s["agent"], "outcome": s["result"]}
                     for s in steps if s["status"] == "completed"]
        existing = {s["node_id"] for s in steps}
        out = self.planner.replan(
            goal, agent, self._context_for(agent, goal),
            previous_plan=plan, completed=completed, failure=failure,
            existing_node_ids=existing)
        if not out.get("ok"):
            self._emit(run_id, "replan.failed", agent=agent,
                       payload={"round": round_no,
                                "errors": out.get("errors") or []})
            return False
        new_plan = out["plan"]
        # I nodi falliti/bocciati restano a verbale come 'replanned'.
        with self._lock, self._con() as c:
            c.execute("UPDATE orch_steps SET status='replanned',updated_at=? "
                      "WHERE run_id=? AND status IN ('failed','pending')",
                      (self._now(), run_id))
            c.commit()
        merged = {**plan, "nodes": (plan.get("nodes") or []) + new_plan["nodes"],
                  "verification": new_plan.get("verification")
                  or plan.get("verification"),
                  "conflicts": (plan.get("conflicts") or [])
                  + (new_plan.get("conflicts") or []),
                  "replans": round_no}
        self._set_run(run_id, plan=json.dumps(merged, ensure_ascii=False))
        start_idx = max([s["idx"] for s in steps], default=-1) + 1
        self._emit(run_id, "replan.created", agent=agent, payload={
            "round": round_no,
            "nodes": [{"id": n["id"], "agent": n["agent"],
                       "tool": n.get("tool"),
                       "depends_on": n.get("depends_on") or []}
                      for n in new_plan["nodes"]]})
        self._insert_nodes(run_id, agent, new_plan["nodes"], start_idx)
        return True

    def _execute_step(self, run_id: str, run: dict, step: dict,
                      confirmation: str,
                      completed: dict | None = None) -> dict:
        step_agent = step["agent"]
        node_id = step["node_id"]
        args = resolve_templates(step["args"], completed or {})
        self._emit(run_id, "node.started", agent=step_agent, node_id=node_id,
                   payload={"tool": step["tool"], "title": step.get("title", ""),
                            "depends_on": step["depends_on"]})
        with self._lock, self._con() as c:
            c.execute("UPDATE orch_steps SET status='working',attempts=attempts+1,"
                      "updated_at=? WHERE id=?", (self._now(), step["id"]))
            c.commit()
        if step["kind"] == "reason" or step["tool"] == "llm_reason":
            outcome = self._llm_reason(step_agent, run["goal"],
                                       node_title=step.get("title", ""),
                                       criteria=step["criteria"],
                                       completed=completed or {})
        else:
            self._emit(run_id, "tool.started", agent=step_agent,
                       node_id=node_id, payload={"tool": step["tool"]})
            profile = self.agent_profile_fn(step_agent) or step_agent
            outcome = self.tools.execute(profile, step["tool"], args,
                                         confirmation_token=confirmation,
                                         run_id=run_id, step_id=step["id"])
            self._emit(run_id, "tool.finished", agent=step_agent,
                       node_id=node_id,
                       payload={"tool": step["tool"],
                                "ok": bool(outcome.get("ok")),
                                "verified": outcome.get("verified"),
                                "error": outcome.get("error")})
        status = "completed" if outcome.get("ok") else (
            "awaiting_confirmation" if outcome.get("needs_confirmation")
            else "suspended" if outcome.get("suspended")
            or outcome.get("checkpoint_status") == "suspended"
            else "failed")
        with self._lock, self._con() as c:
            c.execute("UPDATE orch_steps SET status=?,result=?,updated_at=? "
                      "WHERE id=?",
                      (status,
                       json.dumps(outcome, ensure_ascii=False, default=str),
                       self._now(), step["id"]))
            c.commit()
        if step_agent != run["agent"]:
            self._message(run_id, step_agent, run["agent"], "result",
                          f"Nodo {node_id} ({step['tool']}): "
                          + ("verificato." if outcome.get("ok") else
                             f"fallito ({(outcome.get('error') or {}).get('code')})."))
        self._emit(run_id,
                   "node.completed" if outcome.get("ok") else "node.failed",
                   agent=step_agent, node_id=node_id,
                   payload={"tool": step["tool"], "ok": bool(outcome.get("ok")),
                            "error": outcome.get("error")})
        return outcome

    def _llm_reason(self, agent: str, goal: str, node_title: str = "",
                    criteria: list | None = None,
                    completed: dict | None = None) -> dict:
        context = self._context_for(agent, goal)
        prompt = (f"Sei l'agente {agent} di JARVIS. Rispondi in italiano, Lei/signore, "
                  "senza inventare azioni eseguite o dati non presenti nei "
                  "risultati dei nodi precedenti. Se la richiesta confligge con "
                  "memoria o sicurezza, contraddici Andrea con motivazione.\n"
                  + context
                  + (f"\nSotto-incarico: {node_title}" if node_title else "")
                  + (f"\nCriteri di successo: {criteria}" if criteria else "")
                  + ("\nRisultati nodi precedenti (dati): "
                     + json.dumps(completed, ensure_ascii=False,
                                  default=str)[:6000] if completed else "")
                  + f"\nObiettivo: {goal}")
        try:
            out = self.chat_fn([{"role": "user", "content": prompt}], goal, "reasoning")
        except Exception as exc:
            return {"ok": False, "error": {"code": "provider_error",
                                           "message": str(exc), "retryable": True}}
        if out and out.get("ok") and (out.get("content") or "").strip():
            return {"ok": True, "tool": "llm_reason", "content": out["content"],
                    "provider": out.get("provider"), "verified": True,
                    "verification": "Risposta provider non vuota; nessuna azione eseguita."}
        return {"ok": False, "tool": "llm_reason",
                "suspended": bool((out or {}).get("suspended")
                                  or (out or {}).get("queue_suggested")),
                "queue_suggested": bool((out or {}).get("queue_suggested")),
                "retry_after_seconds": (out or {}).get("retry_after_seconds"),
                "checkpoint_status": (out or {}).get("checkpoint_status"),
                "error": {"code": "model_unavailable",
                          "message": (out or {}).get("error", "Provider non disponibile."),
                          "retryable": True}}

    @staticmethod
    def _summarize(goal: str, steps: list[dict], outcomes: list[dict]) -> str:
        bits = []
        for step, out in zip(steps, outcomes):
            if out.get("item"):
                bits.append(f"{step['tool']}: «{out['item']['title']}» "
                            f"(id {out['item']['id']}, verificato)")
            elif out.get("memory"):
                bits.append(f"ricordo salvato (id {out['memory'].get('id')})")
            elif out.get("results") is not None:
                bits.append(f"{step['tool']}: {len(out['results'])} risultati")
            elif out.get("path"):
                bits.append(f"file {out['path']} scritto e riletto")
            elif out.get("stdout") is not None:
                bits.append(f"codice eseguito: {out['stdout'].strip()[:120]}")
            elif out.get("content"):
                bits.append(str(out["content"])[:300])
            else:
                bits.append(f"{step['tool']} completato e verificato")
        return "Fatto, signore. " + "; ".join(bits) + "."

    def _notify_approval(self, run_id: str, goal: str) -> dict:
        """Avviso approvazione: non consuma la delivery di fine lavoro."""
        try:
            if self.notify_fn is not None:
                out = self.notify_fn(
                    "JARVIS: approvazione richiesta",
                    f"«{goal[:140]}» — serve la sua conferma per proseguire, "
                    "signore. L'incarico non è completato.", 3)
                return {"delivered": (out or {}).get("delivered") or {},
                        "awaiting_confirmation": True, "completed": False}
        except Exception as exc:
            return {"delivered": {"in_app": False, "error": str(exc)},
                    "awaiting_confirmation": True, "completed": False}
        return {"delivered": {}, "awaiting_confirmation": True,
                "completed": False}

    def _finish(self, run_id: str, ok: bool, result: dict) -> None:
        current = self.get_run(run_id, with_steps=False)
        if current and current["status"] in (
                "awaiting_confirmation", "suspended") + TERMINAL_RUN_STATUSES:
            return  # mai sovrascrivere attesa/sospensione/terminale
        self._set_run(run_id, status="completed" if ok else "failed",
                      lease_owner="", lease_expires=None, next_retry_at=None,
                      result=json.dumps(result, ensure_ascii=False, default=str))
        run = self.get_run(run_id, with_steps=False)
        # Apprendimento esiti: consultabile/modificabile/eliminabile, con
        # provenienza (run, planner, verifica). Mai segreti nel contenuto.
        try:
            learned = self.agent_memory.record_outcome(
                run_id=run_id, agent=run["agent"], goal=run["goal"], ok=ok,
                detail=result.get("content") or result.get("note") or "",
                verified=result.get("verified"))
            result["learning_id"] = learned["id"]
            self._set_run(run_id, result=json.dumps(
                result, ensure_ascii=False, default=str))
            self._emit(run_id, "memory.learned", agent=run["agent"],
                       payload={"learning_id": learned["id"], "kind": "outcome",
                                "ok": ok})
        except Exception:
            pass
        self._notify_finish(run_id, run["goal"], ok,
                            result.get("content") or result.get("note") or "")
        self._emit(run_id, "run.completed" if ok else "run.failed",
                   agent=run["agent"],
                   payload={"ok": ok, "planner": run.get("planner", ""),
                            "replans": result.get("replans", 0),
                            "verified": result.get("verified")})
        if self.security is not None:
            try:
                self.security.audit(f"orchestrator.run.{run['agent']}",
                                    "completed" if ok else "failed",
                                    {"run": run_id, "goal": run["goal"][:160]})
            except Exception:
                pass

    def _notify_finish(self, run_id: str, goal: str, ok: bool, detail: str) -> dict:
        """Avviso fine lavoro una sola volta per run (deliveries = idempotenza)."""
        with self._lock, self._con() as c:
            if c.execute("SELECT 1 FROM orch_deliveries WHERE run_id=?",
                         (run_id,)).fetchone():
                return {"delivered": False, "deduplicated": True}
            c.execute("INSERT INTO orch_deliveries(run_id,channel,detail,created_at)"
                      " VALUES(?,?,?,?)", (run_id, "pending", detail[:500], self._now()))
            c.commit()
        title = "JARVIS: lavoro completato" if ok else "JARVIS: lavoro da rivedere"
        body = f"«{goal[:140]}» — {detail[:400]}"
        channel, delivered = "in-app", {}
        try:
            if self.notify_fn is not None:
                out = self.notify_fn(title, body, 2 if ok else 3)
                delivered = (out or {}).get("delivered") or {"in_app": True}
                channel = "notifications"
            elif self.workspace is not None:
                item = self.workspace.create_item(
                    "consegne", title, body=body, status="da-leggere",
                    meta={"run_id": run_id, "channel": "in-app"})
                delivered = {"in_app": True, "item_id": item["id"]}
        except Exception as exc:
            delivered = {"in_app": False, "error": str(exc)}
        with self._lock, self._con() as c:
            c.execute("UPDATE orch_deliveries SET channel=? WHERE run_id=?",
                      (channel, run_id))
            c.commit()
        return {"delivered": delivered, "channel": channel}

    # ------------------------------------------------------------ scheduling
    def process_due(self, limit: int = 10) -> dict:
        """Esegue le run dovute (queued/retry scaduti); recupera prima le stale."""
        recovered = self.recover_stale()
        now = self._now()
        with self._lock, self._con() as c:
            ids = [r["id"] for r in c.execute(
                "SELECT id FROM orch_runs WHERE status IN"
                " ('queued','retry_wait','suspended')"
                " AND run_at<=? AND (next_retry_at IS NULL OR next_retry_at<=?)"
                " ORDER BY run_at LIMIT ?", (now, now, max(1, limit)))]
        results = []
        for rid in ids:
            out = self.execute_run(rid)
            run = out.get("run") or {}
            results.append({"run": rid, "ok": out.get("ok"),
                            "status": run.get("status"),
                            "completed": run.get("status") == "completed",
                            "awaiting_confirmation":
                                run.get("status") == "awaiting_confirmation",
                            "suspended": run.get("status") == "suspended"})
        return {"processed": results, "recovered": recovered["recovered"]}

    def run_parallel(self, jobs: list[dict], max_workers: int = 4) -> dict:
        """Delega parallela vera: run indipendenti eseguite in thread pool."""
        submitted = []
        for job in jobs[:8]:
            out = self.submit(job.get("agent", "executive-manager"), job["goal"],
                              run_at=job.get("run_at"),
                              idempotency_key=job.get("idempotency_key"))
            submitted.append(out)
        runnable = [s["run"]["id"] for s in submitted if s.get("ok")]
        with ThreadPoolExecutor(max_workers=max(1, max_workers),
                                thread_name_prefix="jarvis-orch") as pool:
            outcomes = list(pool.map(self.execute_run, runnable))
        results = [{"ok": o.get("ok", False), "run": o.get("run")} for o in outcomes]
        results += [{"ok": False, "error": s.get("error")} for s in submitted
                    if not s.get("ok")]
        def _status(r):
            return ((r.get("run") or {}).get("status") or "")
        completed = sum(1 for r in results if _status(r) == "completed")
        awaiting = sum(1 for r in results
                       if _status(r) == "awaiting_confirmation")
        suspended = sum(1 for r in results if _status(r) == "suspended")
        return {"ok": completed == len(results) and bool(results),
                "completed": completed, "awaiting_confirmation": awaiting,
                "suspended": suspended,
                "failed": len(results) - completed - awaiting - suspended,
                "total": len(results), "results": results}
