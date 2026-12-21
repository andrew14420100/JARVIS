"""Orchestratore persistente JARVIS: run/step con checkpoint, lease, retry.

Un incarico è una `run` SQLite con passi (`orch_steps`) pianificati, eseguiti
tramite il ToolRegistry, osservati e verificati deterministicamente (record
riletto, file riletto, exit code). Se un passo fallisce in modo ritentabile si
riprova con backoff; i passi già completati non si rieseguono mai (checkpoint
+ chiavi di idempotenza nei tool), quindi una run sopravvive al riavvio del
processo: le run `working` con lease scaduto tornano in coda
(`recover_stale`) e riprendono dal passo giusto.

Pianificazione: se un provider LLM è configurato si usa la sua interfaccia
esistente chiedendo un piano JSON validato contro il catalogo tool; altrimenti
un planner deterministico a regole dichiarate (pattern italiani espliciti) —
mai risposte predefinite spacciate per ragionamento. Il piano dichiara sempre
`planner: llm|deterministico`.

Auto-learning consumato: le procedure approvate (tabella `learnings` del
workspace) entrano nel contesto di pianificazione/chat e le loro direttive
strutturate (`chiave=valore` o «prefisso [X]» per le note) cambiano davvero
il piano; il revert riattiva la versione precedente già approvata.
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
                "completed", "failed", "cancelled")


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
                 lease_seconds: float = 180.0, clock: Callable[[], float] = time.time):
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
        self._publish("orchestrator.run.queued", {"run": run_id, "agent": agent})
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
                "planner": "llm se provider configurato, altrimenti deterministico dichiarato",
                "llm_available": bool(self._llm_available())}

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
                " ('queued','retry_wait','awaiting_confirmation')"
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
        return "\n".join(parts)

    def _plan(self, agent: str, goal: str) -> tuple[list[dict], str, str]:
        """(passi, planner, nota). LLM solo se configurato; fallback dichiarato."""
        directives = self.learnings.directives(goal) if self.learnings else {}
        if self._llm_available():
            plan = self._llm_plan(agent, goal)
            if plan:
                return plan, "llm", "Piano JSON del provider, validato contro i tool."
        steps = deterministic_plan(goal, agent, directives, now=self._now())
        if steps:
            note = "Planner deterministico a regole (nessun provider LLM configurato"
            note += " o piano LLM non valido)." if self._llm_available() else ")."
            return steps, "deterministico", note
        if self._llm_available():
            return ([{"tool": "llm_reason", "args": {"goal": goal}, "agent": agent,
                      "why": "Ragionamento LLM senza tool"}], "llm",
                    "Nessun tool applicabile: risposta ragionata del provider.")
        return [], "deterministico", (
            "Nessun pattern operativo riconosciuto e nessun provider LLM "
            "configurato: non invento un piano, signore. Riformuli con un'azione "
            "concreta (nota/attività/evento/ricerca/file/GitHub) o configuri un provider.")

    def _llm_plan(self, agent: str, goal: str) -> list[dict] | None:
        catalog = [t for t in self.tools.catalog(agent) if t["allowed_for_agent"]]
        prompt = (
            "Sei il pianificatore di JARVIS. Rispondi SOLO con JSON: "
            '{"steps":[{"tool":"nome","args":{},"agent":"slug","why":"motivo"}]} '
            "usando solo i tool elencati, massimo 8 passi. Se nessun tool serve, "
            'rispondi {"steps":[]}.\nTool disponibili:\n'
            + json.dumps(catalog, ensure_ascii=False)[:6000]
            + "\nContesto:\n" + self._context_for(agent, goal)[:3000]
            + f"\nObiettivo di Andrea: {goal}")
        try:
            out = self.chat_fn([{"role": "user", "content": prompt}], goal, "planning")
        except Exception:
            return None
        if not out or not out.get("ok"):
            return None
        m = re.search(r"\{.*\}", out.get("content", ""), re.S)
        if not m:
            return None
        try:
            raw = json.loads(m.group(0)).get("steps", [])
        except json.JSONDecodeError:
            return None
        steps = []
        for s in raw[:8]:
            if not isinstance(s, dict) or s.get("tool") not in self.tools.tools:
                return None  # piano non valido: fallback deterministico dichiarato
            if not isinstance(s.get("args", {}), dict):
                return None
            steps.append({"tool": s["tool"], "args": s.get("args", {}),
                          "agent": s.get("agent") or TOOL_AGENT.get(s["tool"], agent),
                          "why": str(s.get("why", ""))[:200]})
        return steps or None

    # -------------------------------------------------------------- esecuzione
    def execute_run(self, run_id: str, confirmation_token: str = "") -> dict:
        """Esegue/riprende una run dovuta: pianifica, tool, osserva, verifica, corregge."""
        run = self.get_run(run_id, with_steps=False)
        if run is None:
            return {"ok": False, "error": {"code": "not_found",
                                           "message": f"Run {run_id} inesistente.",
                                           "retryable": False}}
        if run["status"] in ("completed", "failed", "cancelled"):
            return {"ok": run["status"] == "completed", "run": self.get_run(run_id),
                    "already_finished": True}
        if run["run_at"] > self._now():
            return {"ok": True, "run": self.get_run(run_id), "scheduled": True,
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
        self._publish("orchestrator.run.started", {"run": run_id, "agent": run["agent"]})
        try:
            return self._execute_claimed(run_id, owner)
        except Exception as exc:  # la run non resta mai appesa in working
            self._finish(run_id, False, {"ok": False, "error": str(exc)[:500]})
            return {"ok": False, "run": self.get_run(run_id)}

    def _execute_claimed(self, run_id: str, owner: str) -> dict:
        run = self.get_run(run_id)
        agent, goal = run["agent"], run["goal"]
        steps = run["steps"]
        if not steps:  # prima esecuzione: pianifica e checkpoint del piano
            plan, planner, note = self._plan(agent, goal)
            self._set_run(run_id, planner=planner,
                          plan=json.dumps(plan, ensure_ascii=False))
            if not plan:
                result = {"ok": False, "planner": planner, "note": note,
                          "content": note, "verified": False}
                self._finish(run_id, False, result)
                return {"ok": False, "run": self.get_run(run_id)}
            now = self._now()
            with self._lock, self._con() as c:
                for idx, step in enumerate(plan[: self.max_iterations]):
                    args = dict(step.get("args") or {})
                    # Idempotenza per passo: i create non duplicano dopo un crash.
                    if step["tool"] in ("workspace_create", "task_create", "calendar_create"):
                        meta = dict(args.get("meta") or {})
                        meta.setdefault("idempotency_key", f"{run_id}:{idx}")
                        args["meta"] = meta
                    c.execute("INSERT OR IGNORE INTO orch_steps(run_id,idx,agent,tool,"
                              "args,why,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                              (run_id, idx, step.get("agent") or agent, step["tool"],
                               json.dumps(args, ensure_ascii=False),
                               step.get("why", ""), now, now))
                c.commit()
            steps = self.get_run(run_id)["steps"]
            self._message(run_id, "jarvis-core", agent, "plan",
                          f"Piano ({planner}): " + "; ".join(
                              f"{s['agent']}:{s['tool']}" for s in steps))
        with self._lock, self._con() as c:
            confirmation = c.execute("SELECT confirmation FROM orch_runs WHERE id=?",
                                     (run_id,)).fetchone()["confirmation"]
        outcomes: list[dict] = []
        for step in steps:
            if step["status"] == "completed":
                outcomes.append(step["result"] or {})
                continue  # checkpoint: mai rieseguire un passo completato
            self._heartbeat(run_id, owner)
            outcome = self._execute_step(run_id, run, step, confirmation)
            outcomes.append(outcome)
            if outcome.get("needs_confirmation"):
                self._set_run(run_id, status="awaiting_confirmation",
                              lease_owner="", lease_expires=None,
                              result=json.dumps(
                                  {"ok": False, "needs_confirmation": True,
                                   "confirmation": outcome.get("confirmation"),
                                   "note": "In attesa della sua conferma, signore."},
                                  ensure_ascii=False))
                self._notify_finish(run_id, goal, False,
                                    "serve la sua conferma per proseguire")
                return {"ok": False, "needs_confirmation": True,
                        "confirmation": outcome.get("confirmation"),
                        "run": self.get_run(run_id)}
            if not outcome.get("ok"):
                err = outcome.get("error") or {}
                attempts = step["attempts"] + 1
                if err.get("retryable") and attempts < run["max_attempts"]:
                    backoff = min(300.0, self.retry_base * (2 ** (attempts - 1)))
                    self._set_run(run_id, status="retry_wait", lease_owner="",
                                  lease_expires=None,
                                  next_retry_at=self._now() + backoff,
                                  result=json.dumps(
                                      {"ok": False, "retry_in_seconds": backoff,
                                       "error": err}, ensure_ascii=False))
                    return {"ok": False, "retry_wait": True,
                            "retry_in_seconds": backoff, "run": self.get_run(run_id)}
                result = {"ok": False, "planner": run.get("planner") or "",
                          "steps": outcomes, "error": err, "verified": False,
                          "content": f"Passo {step['tool']} fallito: "
                                     f"{err.get('message', 'errore sconosciuto')}"}
                self._finish(run_id, False, result)
                return {"ok": False, "run": self.get_run(run_id)}
        summary = self._summarize(goal, steps, outcomes)
        result = {"ok": True, "planner": self.get_run(run_id, with_steps=False)["planner"],
                  "steps": outcomes, "verified": all(
                      o.get("verified", True) for o in outcomes),
                  "content": summary}
        self._finish(run_id, True, result)
        return {"ok": True, "run": self.get_run(run_id)}

    def _execute_step(self, run_id: str, run: dict, step: dict,
                      confirmation: str) -> dict:
        step_agent = step["agent"]
        if step_agent != run["agent"]:
            self._message(run_id, run["agent"], step_agent, "handoff",
                          f"Ti delego il passo {step['idx'] + 1} ({step['tool']}): "
                          f"{step['why'] or run['goal']}")
        with self._lock, self._con() as c:
            c.execute("UPDATE orch_steps SET status='working',attempts=attempts+1,"
                      "updated_at=? WHERE id=?", (self._now(), step["id"]))
            c.commit()
        if step["tool"] == "llm_reason":
            outcome = self._llm_reason(step_agent, run["goal"])
        else:
            profile = self.agent_profile_fn(step_agent) or step_agent
            outcome = self.tools.execute(profile, step["tool"], step["args"],
                                         confirmation_token=confirmation,
                                         run_id=run_id, step_id=step["id"])
        # Correzione: verifica fallita ma ritentabile -> un secondo tentativo
        # immediato dentro la stessa iterazione (max_iterations resta il tetto).
        if not outcome.get("ok") and (outcome.get("error") or {}).get("code") == \
                "verification_failed" and step["tool"] != "llm_reason":
            profile = self.agent_profile_fn(step_agent) or step_agent
            outcome = self.tools.execute(profile, step["tool"], step["args"],
                                         confirmation_token=confirmation,
                                         run_id=run_id, step_id=step["id"])
            outcome["corrected"] = True
        status = "completed" if outcome.get("ok") else (
            "awaiting_confirmation" if outcome.get("needs_confirmation") else "failed")
        with self._lock, self._con() as c:
            c.execute("UPDATE orch_steps SET status=?,result=?,updated_at=? WHERE id=?",
                      (status, json.dumps(outcome, ensure_ascii=False, default=str),
                       self._now(), step["id"]))
            c.commit()
        if step_agent != run["agent"]:
            self._message(run_id, step_agent, run["agent"], "result",
                          f"Passo {step['tool']}: "
                          + ("verificato." if outcome.get("ok")
                             else f"fallito ({(outcome.get('error') or {}).get('code')})."))
        self._publish("orchestrator.step.finished",
                      {"run": run_id, "step": step["idx"], "tool": step["tool"],
                       "agent": step_agent, "ok": bool(outcome.get("ok"))})
        return outcome

    def _llm_reason(self, agent: str, goal: str) -> dict:
        context = self._context_for(agent, goal)
        prompt = (f"Sei l'agente {agent} di JARVIS. Rispondi in italiano, Lei/signore, "
                  "senza inventare azioni eseguite.\n" + context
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

    def _finish(self, run_id: str, ok: bool, result: dict) -> None:
        self._set_run(run_id, status="completed" if ok else "failed",
                      lease_owner="", lease_expires=None, next_retry_at=None,
                      result=json.dumps(result, ensure_ascii=False, default=str))
        run = self.get_run(run_id, with_steps=False)
        self._notify_finish(run_id, run["goal"], ok,
                            result.get("content") or result.get("note") or "")
        self._publish("orchestrator.run.finished",
                      {"run": run_id, "ok": ok, "agent": run["agent"]})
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
                "SELECT id FROM orch_runs WHERE status IN ('queued','retry_wait')"
                " AND run_at<=? AND (next_retry_at IS NULL OR next_retry_at<=?)"
                " ORDER BY run_at LIMIT ?", (now, now, max(1, limit)))]
        results = [{"run": rid, "ok": self.execute_run(rid).get("ok")} for rid in ids]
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
        completed = sum(1 for r in results if r.get("ok"))
        return {"ok": completed == len(results) and bool(results),
                "completed": completed, "total": len(results), "results": results}
