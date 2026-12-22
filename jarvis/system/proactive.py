"""Proattività persistente: briefing, anomalie, suggerimenti, incompleti.

Avvisi, briefing e suggerimenti vivono su SQLite (stesso DB della memoria
quando disponibile; fallback in-memory dichiarato per i fake di test).
Distinzione netta: azioni autonome (eseguibili dal tick) vs azioni che
richiedono approvazione (`awaiting_confirmation`, mai `completed` finché
Andrea non approva ed esegue). Briefing mattina/sera idempotenti per
giorno, con recupero se il server era spento all'orario previsto.
"""
from __future__ import annotations
import json, sqlite3, threading, time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Callable

NOTICE_KINDS = ("info", "work_done", "work_failed", "approval", "briefing",
                "anomaly", "deadline", "automation", "service", "suggestion",
                "incomplete", "project")


@dataclass(slots=True)
class Notice:
    title: str
    body: str
    priority: int = 2
    ts: float = field(default_factory=time.time)
    delivered: bool = False
    id: int | None = None
    kind: str = "info"
    status: str = "pending"  # pending|delivered|awaiting_confirmation|completed|suppressed
    requires_approval: bool = False
    dedupe_key: str | None = None
    action: dict | None = None

    def as_dict(self):
        d = asdict(self)
        d["completed"] = self.status == "completed"
        d["awaiting_confirmation"] = self.status == "awaiting_confirmation"
        return d


@dataclass(slots=True)
class Suggestion:
    """Proposta proattiva: autonoma o in attesa di approvazione."""
    title: str
    body: str = ""
    kind: str = "suggestion"
    requires_approval: bool = True
    action: dict = field(default_factory=dict)
    status: str = "awaiting_confirmation"  # awaiting_confirmation|autonomous|completed|rejected|failed
    id: int | None = None
    dedupe_key: str | None = None
    created_at: float = field(default_factory=time.time)
    decided_at: float | None = None
    result: dict | None = None

    def as_dict(self):
        d = asdict(self)
        d["completed"] = self.status == "completed"
        d["awaiting_confirmation"] = self.status == "awaiting_confirmation"
        d["autonomous"] = not self.requires_approval
        return d


@dataclass(slots=True)
class Briefing:
    kind: str  # morning|evening
    day: str
    text: str
    data: dict = field(default_factory=dict)
    id: int | None = None
    created_at: float = field(default_factory=time.time)
    deduplicated: bool = False

    def as_dict(self):
        return asdict(self)


class ProactiveEngine:
    def __init__(self, memory, events, monitor_fn: Callable[[], dict],
                 clock: Callable[[], float] = time.time):
        self.memory, self.events, self.monitor_fn = memory, events, monitor_fn
        self._clock = clock
        self.notices: list[Notice] = []
        self._lock = threading.RLock()
        self._last_by_key: dict[str, float] = {}
        self.flows = None  # SectionFlows collegato dal coordinatore/worker
        self.context_provider: Callable[[], dict] | None = None
        self._suggestions_mem: list[Suggestion] = []
        self._briefings_mem: list[Briefing] = []
        self._persistent = self._init_tables()

    # --- persistenza (DB memoria se disponibile) ---
    def _con(self):
        con_fn = getattr(self.memory, "_con", None)
        if con_fn is None:
            return None
        try:
            return con_fn()
        except Exception:
            return None

    def _init_tables(self) -> bool:
        c = self._con()
        if c is None:
            return False
        try:
            with c:
                c.executescript("""
                CREATE TABLE IF NOT EXISTS proactive_notices(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
                  title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
                  priority INTEGER NOT NULL DEFAULT 2, delivered INTEGER NOT NULL DEFAULT 0,
                  kind TEXT NOT NULL DEFAULT 'info', status TEXT NOT NULL DEFAULT 'pending',
                  requires_approval INTEGER NOT NULL DEFAULT 0,
                  dedupe_key TEXT, action TEXT);
                CREATE INDEX IF NOT EXISTS idx_proactive_notices
                  ON proactive_notices(status, id);
                CREATE TABLE IF NOT EXISTS proactive_briefings(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
                  day TEXT NOT NULL, text TEXT NOT NULL, data TEXT NOT NULL DEFAULT '{}',
                  created_at REAL NOT NULL, UNIQUE(kind, day));
                CREATE TABLE IF NOT EXISTS proactive_suggestions(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                  body TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'suggestion',
                  requires_approval INTEGER NOT NULL DEFAULT 1,
                  action TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL,
                  dedupe_key TEXT, created_at REAL NOT NULL,
                  decided_at REAL, result TEXT);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_proactive_suggestions_dedupe
                  ON proactive_suggestions(dedupe_key) WHERE dedupe_key IS NOT NULL
                  AND status IN ('awaiting_confirmation','autonomous');
                CREATE TABLE IF NOT EXISTS proactive_dedupe(
                  key TEXT PRIMARY KEY, last_ts REAL NOT NULL);
                """)
                c.commit()
            return True
        except Exception:
            return False

    @property
    def persistent(self) -> bool:
        return self._persistent

    @property
    def dnd(self) -> bool:
        return bool(self.memory.get_setting("do_not_disturb", False))

    def set_dnd(self, enabled: bool) -> bool:
        self.memory.set_setting("do_not_disturb", bool(enabled))
        return bool(enabled)

    # --- configurazione briefing ---
    def briefing_config(self) -> dict:
        cfg = {}
        try:
            cfg = self.memory.get_setting("proactive_briefings", {}) or {}
        except Exception:
            cfg = {}
        return {"enabled": cfg.get("enabled", True),
                "morning": cfg.get("morning", "08:00"),
                "evening": cfg.get("evening", "21:00")}

    def configure_briefings(self, *, morning: str | None = None,
                            evening: str | None = None,
                            enabled: bool | None = None) -> dict:
        cfg = self.briefing_config()
        for key, val in (("morning", morning), ("evening", evening)):
            if val is not None:
                hh, _, mm = str(val).partition(":")
                if not (hh.isdigit() and mm.isdigit()
                        and 0 <= int(hh) <= 23 and 0 <= int(mm) <= 59):
                    raise ValueError(f"Orario briefing non valido: {val!r} (HH:MM)")
                cfg[key] = f"{int(hh):02d}:{int(mm):02d}"
        if enabled is not None:
            cfg["enabled"] = bool(enabled)
        self.memory.set_setting("proactive_briefings", cfg)
        return cfg

    def attach_flows(self, flows) -> None:
        self.flows = flows

    def attach_context_provider(self, fn: Callable[[], dict]) -> None:
        self.context_provider = fn

    # --- avvisi ---
    def _dedupe_seen(self, key: str, cooldown: float, now: float) -> bool:
        if self._persistent:
            c = self._con()
            with c:
                row = c.execute("SELECT last_ts FROM proactive_dedupe WHERE key=?",
                                (key,)).fetchone()
                last = float(row[0]) if row else 0.0
                if now - last < cooldown:
                    return True
                c.execute("INSERT INTO proactive_dedupe(key,last_ts) VALUES(?,?)"
                          " ON CONFLICT(key) DO UPDATE SET last_ts=excluded.last_ts",
                          (key, now))
                c.commit()
            return False
        with self._lock:
            if now - self._last_by_key.get(key, 0) < cooldown:
                return True
            self._last_by_key[key] = now
            return False

    def notify(self, title: str, body: str, priority: int = 2,
               key: str | None = None, cooldown_seconds: float = 0,
               kind: str = "info", requires_approval: bool = False,
               action: dict | None = None) -> dict:
        """Avviso persistente con dedupe; approvazione != completato."""
        now = self._clock()
        if key and cooldown_seconds > 0 and self._dedupe_seen(key, cooldown_seconds, now):
            return {"title": title, "body": body, "priority": priority, "ts": now,
                    "delivered": False, "suppressed": True, "deduplicated": True,
                    "kind": kind,
                    "status": "awaiting_confirmation" if requires_approval else "suppressed",
                    "requires_approval": requires_approval,
                    "completed": False,
                    "awaiting_confirmation": requires_approval}
        n = Notice(title, body, priority, ts=now, kind=kind,
                   requires_approval=requires_approval, dedupe_key=key,
                   action=action)
        n.delivered = (not self.dnd) or priority >= 4
        n.status = ("awaiting_confirmation" if requires_approval
                    else "delivered" if n.delivered else "pending")
        if self._persistent:
            c = self._con()
            with c:
                cur = c.execute(
                    "INSERT INTO proactive_notices(ts,title,body,priority,delivered,"
                    "kind,status,requires_approval,dedupe_key,action)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (now, title, body, priority, int(n.delivered), kind, n.status,
                     int(requires_approval), key,
                     json.dumps(action) if action else None))
                c.commit()
                n.id = int(cur.lastrowid)
        with self._lock:
            self.notices.append(n)
            self.notices = self.notices[-200:]
        if n.delivered:
            try:
                self.events.publish("proactive.notice", n.as_dict(), "proactive")
            except Exception:
                pass
        return n.as_dict()

    def list_notices(self, limit: int = 50, status: str | None = None) -> list[dict]:
        if self._persistent:
            q, args = "SELECT * FROM proactive_notices", []
            if status:
                q += " WHERE status=?"; args.append(status)
            q += " ORDER BY id DESC LIMIT ?"
            args.append(max(1, min(limit, 500)))
            c = self._con()
            with c:
                c.row_factory = sqlite3.Row
                rows = c.execute(q, args).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["delivered"] = bool(d["delivered"])
                d["requires_approval"] = bool(d["requires_approval"])
                d["action"] = json.loads(d["action"]) if d.get("action") else None
                d["completed"] = d["status"] == "completed"
                d["awaiting_confirmation"] = d["status"] == "awaiting_confirmation"
                out.append(d)
            return out
        with self._lock:
            rows = [n.as_dict() for n in self.notices
                    if status is None or n.status == status]
            return rows[-limit:][::-1]

    def acknowledge_notice(self, notice_id: int) -> dict | None:
        """Segna letto/completato un avviso (mai un awaiting senza decisione)."""
        if self._persistent:
            c = self._con()
            with c:
                cur = c.execute(
                    "UPDATE proactive_notices SET status='completed'"
                    " WHERE id=? AND status != 'awaiting_confirmation'",
                    (notice_id,))
                c.commit()
                changed = cur.rowcount > 0
            rows = [n for n in self.list_notices(limit=500) if n["id"] == notice_id]
            if not rows:
                return None
            return {**rows[0], "acknowledged": changed}
        with self._lock:
            for n in self.notices:
                if n.id == notice_id:
                    changed = n.status != "awaiting_confirmation"
                    if changed:
                        n.status = "completed"
                    return {**n.as_dict(), "acknowledged": changed}
        return None

    def notify_work_done(self, title: str, detail: str = "", ok: bool = True) -> dict:
        out = self.notify(f"{'Lavoro completato' if ok else 'Lavoro fallito'}: {title}",
                          detail or ("Fatto, signore." if ok else "Serve la sua attenzione, signore."),
                          2 if ok else 4,
                          key=f"work-done:{title}", cooldown_seconds=60,
                          kind="work_done" if ok else "work_failed")
        out["completed"] = bool(ok) and not out.get("suppressed")
        out["awaiting_confirmation"] = False
        return out

    def notify_approval_needed(self, title: str, detail: str = "",
                               action: dict | None = None) -> dict:
        out = self.notify(f"Approvazione richiesta: {title}",
                          detail or "In attesa della sua decisione, signore.", 3,
                          key=f"approval:{title}", cooldown_seconds=300,
                          kind="approval", requires_approval=True, action=action)
        out["completed"] = False
        out["awaiting_confirmation"] = True
        return out

    # --- suggerimenti autonomi vs approvazione ---
    def add_suggestion(self, title: str, body: str = "", *,
                       kind: str = "suggestion", requires_approval: bool = True,
                       action: dict | None = None,
                       dedupe_key: str | None = None) -> dict:
        status = "awaiting_confirmation" if requires_approval else "autonomous"
        now = self._clock()
        if self._persistent:
            c = self._con()
            with c:
                if dedupe_key:
                    c.row_factory = sqlite3.Row
                    existing = c.execute(
                        "SELECT * FROM proactive_suggestions WHERE dedupe_key=?"
                        " AND status IN ('awaiting_confirmation','autonomous')",
                        (dedupe_key,)).fetchone()
                    if existing:
                        return {**self._suggestion_row(existing),
                                "deduplicated": True}
                cur = c.execute(
                    "INSERT INTO proactive_suggestions(title,body,kind,"
                    "requires_approval,action,status,dedupe_key,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (title, body, kind, int(requires_approval),
                     json.dumps(action or {}), status, dedupe_key, now))
                c.commit()
                sid = int(cur.lastrowid)
            return self.get_suggestion(sid)
        with self._lock:
            for s in self._suggestions_mem:
                if dedupe_key and s.dedupe_key == dedupe_key \
                        and s.status in ("awaiting_confirmation", "autonomous"):
                    return {**s.as_dict(), "deduplicated": True}
            s = Suggestion(title, body, kind, requires_approval, action or {},
                           status, id=len(self._suggestions_mem) + 1,
                           dedupe_key=dedupe_key, created_at=now)
            self._suggestions_mem.append(s)
            return s.as_dict()

    @staticmethod
    def _suggestion_row(r) -> dict:
        d = dict(r)
        d["requires_approval"] = bool(d["requires_approval"])
        d["action"] = json.loads(d["action"] or "{}")
        d["result"] = json.loads(d["result"]) if d.get("result") else None
        d["completed"] = d["status"] == "completed"
        d["awaiting_confirmation"] = d["status"] == "awaiting_confirmation"
        d["autonomous"] = not d["requires_approval"]
        return d

    def get_suggestion(self, sid: int) -> dict | None:
        if self._persistent:
            c = self._con()
            with c:
                c.row_factory = sqlite3.Row
                r = c.execute("SELECT * FROM proactive_suggestions WHERE id=?",
                              (sid,)).fetchone()
            return self._suggestion_row(r) if r else None
        with self._lock:
            for s in self._suggestions_mem:
                if s.id == sid:
                    return s.as_dict()
        return None

    def list_suggestions(self, status: str | None = None,
                         limit: int = 50) -> list[dict]:
        if self._persistent:
            q, args = "SELECT * FROM proactive_suggestions", []
            if status:
                q += " WHERE status=?"; args.append(status)
            q += " ORDER BY id DESC LIMIT ?"
            args.append(max(1, min(limit, 500)))
            c = self._con()
            with c:
                c.row_factory = sqlite3.Row
                return [self._suggestion_row(r) for r in c.execute(q, args).fetchall()]
        with self._lock:
            return [s.as_dict() for s in self._suggestions_mem
                    if status is None or s.status == status][-limit:][::-1]

    def _decide_suggestion(self, sid: int, status: str,
                           result: dict | None = None) -> dict | None:
        now = self._clock()
        if self._persistent:
            c = self._con()
            with c:
                c.execute("UPDATE proactive_suggestions SET status=?,decided_at=?,"
                          "result=? WHERE id=?",
                          (status, now,
                           json.dumps(result) if result is not None else None, sid))
                c.commit()
            return self.get_suggestion(sid)
        with self._lock:
            for s in self._suggestions_mem:
                if s.id == sid:
                    s.status, s.decided_at, s.result = status, now, result
                    return s.as_dict()
        return None

    def approve_suggestion(self, sid: int,
                           executor: Callable[[dict], dict] | None = None) -> dict:
        """Approva ed esegue (se executor) un suggerimento in attesa.
        Senza executor resta approvato-da-eseguire: non `completed`."""
        current = self.get_suggestion(sid)
        if current is None:
            return {"ok": False, "error": "Suggerimento inesistente."}
        if current["status"] == "completed":
            return {"ok": True, "suggestion": current, "deduplicated": True}
        if current["status"] not in ("awaiting_confirmation", "autonomous"):
            return {"ok": False, "suggestion": current,
                    "error": f"Suggerimento in stato {current['status']}: non approvabile."}
        if executor is None:
            updated = self._decide_suggestion(
                sid, "autonomous", {"approved": True, "executed": False})
            return {"ok": True, "suggestion": updated, "executed": False,
                    "note": "Approvato, signore: in attesa di esecuzione, "
                            "non ancora completato."}
        try:
            result = executor(current) or {}
            ok = bool(result.get("ok", True))
        except Exception as exc:
            result, ok = {"ok": False, "error": str(exc)}, False
        updated = self._decide_suggestion(
            sid, "completed" if ok else "failed", result)
        return {"ok": ok, "suggestion": updated, "executed": True}

    def reject_suggestion(self, sid: int) -> dict:
        current = self.get_suggestion(sid)
        if current is None:
            return {"ok": False, "error": "Suggerimento inesistente."}
        if current["status"] == "completed":
            return {"ok": False, "suggestion": current,
                    "error": "Già completato: non rifiutabile."}
        return {"ok": True,
                "suggestion": self._decide_suggestion(sid, "rejected")}

    def run_autonomous_suggestions(
            self, executor: Callable[[dict], dict], limit: int = 10) -> list[dict]:
        """Esegue SOLO i suggerimenti autonomi; gli awaiting restano fermi."""
        out = []
        for s in self.list_suggestions(status="autonomous", limit=limit):
            out.append(self.approve_suggestion(s["id"], executor=executor))
        return out

    # --- briefing mattina/sera ---
    def _context(self, context: dict | None) -> dict:
        ctx = dict(context or {})
        if not ctx and self.context_provider is not None:
            try:
                ctx = dict(self.context_provider() or {})
            except Exception:
                ctx = {}
        if "briefing" not in ctx and self.flows is not None:
            try:
                ctx["briefing"] = self.flows.office_briefing()
            except Exception:
                pass
            try:
                ctx.setdefault("projects", self.flows.projects_overview())
            except Exception:
                pass
            try:
                ctx.setdefault("automations", self.flows.automations_status())
            except Exception:
                pass
        return ctx

    def _briefing_text(self, kind: str, ctx: dict, now: float) -> tuple[str, dict]:
        when = datetime.fromtimestamp(now).strftime("%d/%m/%Y %H:%M")
        title = "Briefing del mattino" if kind == "morning" else "Briefing della sera"
        lines = [f"{title} del {when}, signore."]
        data: dict[str, Any] = {}
        briefing = ctx.get("briefing") or {}
        if briefing.get("text"):
            lines.append(str(briefing["text"]))
            data["office"] = {k: briefing.get(k) for k in
                              ("tasks", "finance", "pending_deliveries",
                               "queued_communications", "automations")}
        tasks = ctx.get("tasks") or {}
        counts = tasks.get("counts") if isinstance(tasks, dict) else None
        if counts:
            lines.append(f"Attività: {counts.get('open', 0)} aperte, "
                         f"{counts.get('overdue', 0)} scadute, "
                         f"{counts.get('due_today', 0)} in scadenza oggi.")
            data["tasks"] = counts
        deadlines = ctx.get("deadlines") or []
        if deadlines:
            lines.append("Scadenze: " + "; ".join(
                str(d.get("title") if isinstance(d, dict) else d)
                for d in deadlines[:5]) + ".")
            data["deadlines"] = deadlines[:10]
        projects = ctx.get("projects") or []
        if projects:
            bits = []
            for pr in projects[:8]:
                if isinstance(pr, dict):
                    t = pr.get("tasks") or {}
                    bits.append(f"{pr.get('project')}: {t.get('open', 0)} aperte"
                                + (f", {t['overdue']} scadute" if t.get("overdue") else ""))
            if bits:
                lines.append("Progetti: " + "; ".join(bits) + ".")
            data["projects"] = projects[:10]
        automations = ctx.get("automations") or {}
        if automations:
            lines.append(f"Automazioni attive: {automations.get('enabled', 0)}/"
                         f"{automations.get('total', 0)}"
                         + (f", fallite: {len(automations.get('failed_last') or [])}"
                            if automations.get("failed_last") else "") + ".")
            data["automations"] = {k: automations.get(k) for k in
                                   ("total", "enabled", "due_now", "failed_last")}
        services = ctx.get("services") or []
        degraded = [s for s in services if isinstance(s, dict)
                    and s.get("state") not in ("ready", None)]
        if services:
            lines.append("Servizi/provider: " + (
                "tutti pronti." if not degraded else
                "; ".join(f"{s.get('name')}={s.get('state')}" for s in degraded[:6]) + "."))
            data["services"] = services[:15]
        anomalies = ctx.get("anomalies") or []
        if anomalies:
            lines.append("Anomalie: " + "; ".join(str(a)[:160] for a in anomalies[:5]) + ".")
            data["anomalies"] = [str(a)[:300] for a in anomalies[:10]]
        incomplete = ctx.get("incomplete_runs") or ctx.get("incomplete") or []
        if incomplete:
            items = incomplete if isinstance(incomplete, list) else \
                (incomplete.get("runs") or [])
            awaiting = [r for r in items if isinstance(r, dict)
                        and r.get("status") == "awaiting_confirmation"]
            lines.append(f"Lavori incompleti da riprendere: {len(items)}"
                         + (f" (di cui {len(awaiting)} in attesa della sua conferma)"
                            if awaiting else "") + ".")
            data["incomplete"] = items[:10]
        pending = self.list_suggestions(status="awaiting_confirmation", limit=10)
        if pending:
            lines.append(f"Suggerimenti in attesa della sua approvazione: {len(pending)}.")
            data["pending_suggestions"] = [s["title"] for s in pending]
        if len(lines) == 1:
            lines.append("Nessun dato operativo da segnalare dai sistemi collegati.")
        return "\n".join(lines), data

    def generate_briefing(self, kind: str = "morning",
                          context: dict | None = None,
                          now: float | None = None, force: bool = False) -> dict:
        """Briefing persistente, idempotente per (kind, giorno)."""
        if kind not in ("morning", "evening"):
            raise ValueError("kind briefing: morning|evening")
        now = self._clock() if now is None else now
        day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        existing = self.get_briefing(kind, day)
        if existing and not force:
            return {**existing, "deduplicated": True}
        text, data = self._briefing_text(kind, self._context(context), now)
        if self._persistent:
            c = self._con()
            with c:
                c.execute("INSERT INTO proactive_briefings(kind,day,text,data,created_at)"
                          " VALUES(?,?,?,?,?) ON CONFLICT(kind,day) DO UPDATE SET"
                          " text=excluded.text, data=excluded.data,"
                          " created_at=excluded.created_at",
                          (kind, day, text, json.dumps(data, default=str), now))
                c.commit()
            saved = self.get_briefing(kind, day)
        else:
            b = Briefing(kind, day, text, data,
                         id=len(self._briefings_mem) + 1, created_at=now)
            self._briefings_mem = [x for x in self._briefings_mem
                                   if not (x.kind == kind and x.day == day)] + [b]
            saved = b.as_dict()
        self.notify(f"Briefing {'mattina' if kind == 'morning' else 'sera'} pronto",
                    text[:1000], 2, key=f"briefing:{kind}:{day}",
                    cooldown_seconds=3600, kind="briefing")
        return {**saved, "deduplicated": False}

    def get_briefing(self, kind: str, day: str | None = None) -> dict | None:
        day = day or datetime.fromtimestamp(self._clock()).strftime("%Y-%m-%d")
        if self._persistent:
            c = self._con()
            with c:
                c.row_factory = sqlite3.Row
                r = c.execute("SELECT * FROM proactive_briefings WHERE kind=? AND day=?",
                              (kind, day)).fetchone()
            if not r:
                return None
            d = dict(r)
            d["data"] = json.loads(d["data"] or "{}")
            d["deduplicated"] = False
            return d
        for b in self._briefings_mem:
            if b.kind == kind and b.day == day:
                return b.as_dict()
        return None

    def list_briefings(self, limit: int = 20) -> list[dict]:
        if self._persistent:
            c = self._con()
            with c:
                c.row_factory = sqlite3.Row
                rows = c.execute("SELECT * FROM proactive_briefings"
                                 " ORDER BY created_at DESC LIMIT ?",
                                 (max(1, min(limit, 200)),)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["data"] = json.loads(d["data"] or "{}")
                out.append(d)
            return out
        return [b.as_dict() for b in self._briefings_mem[-limit:]][::-1]

    def due_briefings(self, now: float | None = None) -> list[str]:
        """Briefing dovuti oggi (con recupero se il server era spento)."""
        cfg = self.briefing_config()
        if not cfg["enabled"]:
            return []
        now = self._clock() if now is None else now
        local = datetime.fromtimestamp(now)
        due = []
        for kind in ("morning", "evening"):
            hh, mm = (int(x) for x in cfg[kind].split(":"))
            scheduled = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if now >= scheduled.timestamp() \
                    and self.get_briefing(kind, local.strftime("%Y-%m-%d")) is None:
                due.append(kind)
        return due

    # --- incompleti / anomalie / suggerimenti da contesto ---
    def scan_incomplete(self, items: list[dict]) -> list[dict]:
        """Lavori incompleti -> suggerimenti di ripresa (dedupe per id).

        In attesa di conferma: suggerimento con approvazione, mai ripreso
        in autonomia. Sospesi/in coda: ripresa autonoma suggerita.
        """
        out = []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            status = item.get("status", "")
            if status in ("completed", "done", "failed", "cancelled"):
                continue
            rid = item.get("id") or item.get("run_id") or item.get("title", "")
            awaiting = status == "awaiting_confirmation"
            out.append(self.add_suggestion(
                f"Riprendere lavoro incompleto {rid}",
                f"Stato {status}: {str(item.get('goal') or item.get('title') or '')[:200]}",
                kind="incomplete", requires_approval=awaiting,
                action={"type": "resume", "id": rid, "status": status},
                dedupe_key=f"incomplete:{rid}:{status}"))
        return out

    def scan_anomalies(self, context: dict) -> list[dict]:
        out = []
        for anomaly in context.get("anomalies") or []:
            text = str(anomaly)[:300]
            out.append(self.notify("Anomalia rilevata", text, 3,
                                   key=f"anomaly:{text[:80]}",
                                   cooldown_seconds=3600, kind="anomaly"))
        for svc in context.get("services") or []:
            if isinstance(svc, dict) and svc.get("state") in (
                    "cooldown", "budget_exceeded", "down", "degraded"):
                out.append(self.notify(
                    f"Servizio {svc.get('name')} {svc.get('state')}",
                    "Provider/servizio non pronto: failover o ripresa "
                    "automatica al reset, signore.", 3,
                    key=f"service:{svc.get('name')}:{svc.get('state')}",
                    cooldown_seconds=3600, kind="service"))
        automations = context.get("automations") or {}
        for failed in automations.get("failed_last") or []:
            title = failed.get("title") if isinstance(failed, dict) else str(failed)
            out.append(self.notify("Automazione fallita", str(title)[:300], 3,
                                   key=f"automation-failed:{title}",
                                   cooldown_seconds=3600, kind="automation"))
        return out

    def tick(self, now: float | None = None, context: dict | None = None,
             executor: Callable[[dict], dict] | None = None) -> dict:
        """Giro proattivo: briefing dovuti, anomalie, incompleti, sistema.

        Le azioni autonome girano solo con executor fornito; quelle in
        attesa di approvazione non vengono mai eseguite dal tick.
        """
        now = self._clock() if now is None else now
        ctx = self._context(context)
        briefings = [self.generate_briefing(kind, context=ctx, now=now)
                     for kind in self.due_briefings(now)]
        anomalies = self.scan_anomalies(ctx)
        incomplete_raw = ctx.get("incomplete_runs") or ctx.get("incomplete") or []
        incomplete_items = incomplete_raw if isinstance(incomplete_raw, list) \
            else (incomplete_raw.get("runs") or [])
        suggestions = self.scan_incomplete(incomplete_items)
        system_notices = []
        try:
            system_notices = self.check_system()
        except Exception:
            system_notices = []
        autonomous = self.run_autonomous_suggestions(executor) if executor else []
        return {"ts": now, "briefings": briefings, "anomalies": anomalies,
                "incomplete_suggestions": suggestions,
                "system_notices": system_notices,
                "autonomous_executed": autonomous,
                "awaiting_confirmation": len(
                    self.list_suggestions(status="awaiting_confirmation", limit=100))}

    def status(self) -> dict:
        notices = self.list_notices(limit=500)
        suggestions = self.list_suggestions(limit=500)
        def count(rows, status):
            return sum(1 for r in rows if r.get("status") == status)
        return {"persistent": self._persistent,
                "do_not_disturb": self.dnd,
                "briefing_config": self.briefing_config(),
                "due_briefings": self.due_briefings(),
                "latest_briefings": self.list_briefings(limit=4),
                "notices_by_status": {s: count(notices, s) for s in
                                      ("pending", "delivered",
                                       "awaiting_confirmation", "completed")},
                "suggestions_by_status": {s: count(suggestions, s) for s in
                                          ("awaiting_confirmation", "autonomous",
                                           "completed", "rejected", "failed")},
                "awaiting_confirmation": count(suggestions, "awaiting_confirmation"),
                "completed": count(suggestions, "completed")}

    # --- sezioni / sistema / routine (compatibilità) ---
    def run_sections_tick(self, now: float | None = None) -> dict:
        if self.flows is None:
            return {"ok": False, "error": "SectionFlows non collegato a ProactiveEngine."}
        result = self.flows.tick(now)
        return {"ok": True, **result}

    def check_system(self) -> list[dict]:
        s = self.monitor_fn()
        if not s:
            return []
        out = []
        if s["ram"]["percent"] >= 92:
            out.append(self.notify("Memoria elevata", f"RAM al {s['ram']['percent']:.0f}%, signore.", 3,
                                   key="sys:ram", cooldown_seconds=3600, kind="anomaly"))
        if s["cpu"]["percent"] >= 95:
            out.append(self.notify("CPU sotto carico", f"CPU al {s['cpu']['percent']:.0f}%, signore.", 3,
                                   key="sys:cpu", cooldown_seconds=3600, kind="anomaly"))
        for d in s["disks"]:
            if d["percent"] >= 95:
                out.append(self.notify("Disco quasi pieno", f"{d['mount']} al {d['percent']:.0f}%, signore.", 3,
                                       key=f"sys:disk:{d['mount']}", cooldown_seconds=3600,
                                       kind="anomaly"))
        gpu = s["gpu"]
        if gpu.get("available") and (gpu.get("temp_c") or 0) >= 88:
            out.append(self.notify("GPU calda", f"{gpu['name']} a {gpu['temp_c']:.0f}°C, signore.", 4,
                                   key="sys:gpu", cooldown_seconds=1800, kind="anomaly"))
        return [n for n in out if not n.get("suppressed")]

    def add_routine(self, name: str, schedule: str, action: str) -> dict:
        with self.memory._lock, self.memory._con() as c:
            cur = c.execute("INSERT INTO routines(name,schedule,action) VALUES(?,?,?)", (name, schedule, action)); c.commit()
            return {"id": int(cur.lastrowid), "name": name, "schedule": schedule, "action": action, "enabled": True}

    def routines(self) -> list[dict]:
        with self.memory._lock, self.memory._con() as c:
            return [{"id": r["id"], "name": r["name"], "schedule": r["schedule"], "action": r["action"],
                     "enabled": bool(r["enabled"]), "last_run": r["last_run"]}
                    for r in c.execute("SELECT * FROM routines ORDER BY id").fetchall()]

    def ensure_briefing_routines(self) -> list[dict]:
        """Routine giornaliere briefing (oltre al tick con recupero)."""
        cfg = self.briefing_config()
        existing = {(r["name"], r["schedule"]) for r in self.routines()}
        created = []
        for name, sched, action in (
                ("Briefing mattina", f"daily {cfg['morning']}", "briefing_morning"),
                ("Briefing sera", f"daily {cfg['evening']}", "briefing_evening")):
            if (name, sched) not in existing:
                created.append(self.add_routine(name, sched, action))
        return created

    def due_routines(self, now: float | None = None) -> list[dict]:
        now = now or time.time(); due = []
        for r in self.routines():
            if not r["enabled"]: continue
            sched = r["schedule"].strip()
            if sched.startswith("every:"):
                minutes = float(sched.split(":", 1)[1] or 60)
                if not r["last_run"] or now - r["last_run"] >= minutes * 60: due.append(r)
            elif sched.startswith("daily "):
                hhmm = time.strftime("%H:%M", time.localtime(now))
                if hhmm == sched[6:].strip() and (not r["last_run"] or now - r["last_run"] > 3600): due.append(r)
        return due

    def mark_routine_run(self, rid: int) -> None:
        with self.memory._lock, self.memory._con() as c:
            c.execute("UPDATE routines SET last_run=? WHERE id=?", (time.time(), rid)); c.commit()

    def run_due_routines(self, executor) -> list[dict]:
        """Esegue davvero le routine dovute tramite executor(routine)->dict."""
        out = []
        for routine in self.due_routines():
            try:
                result = executor(routine) or {}
                ok = bool(result.get("ok", True))
            except Exception as exc:
                result, ok = {"ok": False, "error": str(exc)}, False
            self.mark_routine_run(routine["id"])
            self.notify_work_done(f"Routine {routine['name']}",
                                  str(result.get("detail") or result.get("error") or ""),
                                  ok=ok)
            out.append({"id": routine["id"], "name": routine["name"],
                        "ok": ok, "result": result,
                        "completed": ok, "awaiting_confirmation": False})
        return out
