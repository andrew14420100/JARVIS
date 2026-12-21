"""Coda attività cloud + scheduler/worker: JARVIS lavora a dispositivi spenti."""
from __future__ import annotations
import json, sqlite3, threading, time, uuid
from pathlib import Path
from typing import Any, Callable

class TaskQueue:
    def __init__(self, db_path: str | Path = "data/jarvis_system.sqlite3"):
        self.path = Path(db_path); self._lock = threading.RLock()
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("""CREATE TABLE IF NOT EXISTS task_queue(
              id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
              run_at REAL NOT NULL, attempts INTEGER DEFAULT 0, result TEXT, created_at REAL NOT NULL)""")
            cols = {r[1] for r in c.execute("PRAGMA table_info(task_queue)")}
            if "dedupe_key" not in cols:  # migrazione additiva, dati preservati
                c.execute("ALTER TABLE task_queue ADD COLUMN dedupe_key TEXT")
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_task_dedupe"
                      " ON task_queue(dedupe_key) WHERE dedupe_key IS NOT NULL"
                      " AND status IN ('queued','running')")
            c.commit()
    def enqueue(self, kind: str, payload: dict, run_at: float | None = None,
                dedupe_key: str | None = None) -> dict:
        """Accoda; con dedupe_key un task attivo uguale non viene duplicato."""
        when = run_at or time.time()
        with self._lock, sqlite3.connect(self.path) as c:
            if dedupe_key:
                c.row_factory = sqlite3.Row
                existing = c.execute(
                    "SELECT id,status,run_at FROM task_queue WHERE dedupe_key=?"
                    " AND status IN ('queued','running')", (dedupe_key,)).fetchone()
                if existing:
                    return {"id": existing["id"], "kind": kind,
                            "status": existing["status"], "run_at": existing["run_at"],
                            "deduped": True}
            tid = uuid.uuid4().hex[:16]
            c.execute("INSERT INTO task_queue(id,kind,payload,run_at,created_at,dedupe_key)"
                      " VALUES(?,?,?,?,?,?)",
                      (tid, kind, json.dumps(payload), when, time.time(), dedupe_key))
            c.commit()
        return {"id": tid, "kind": kind, "status": "queued", "run_at": when}
    def get(self, tid: str) -> dict | None:
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            r = c.execute("SELECT * FROM task_queue WHERE id=?", (tid,)).fetchone()
            if not r: return None
            return {**dict(r), "payload": json.loads(r["payload"]),
                    "result": json.loads(r["result"]) if r["result"] else None}
    def cancel(self, tid: str) -> bool:
        with self._lock, sqlite3.connect(self.path) as c:
            cur = c.execute("UPDATE task_queue SET status='cancelled'"
                            " WHERE id=? AND status='queued'", (tid,)); c.commit()
            return cur.rowcount > 0
    def retry_failed(self, limit: int = 20) -> int:
        """Rimette in coda i falliti (tentativi azzerati), ritorna quanti."""
        with self._lock, sqlite3.connect(self.path) as c:
            cur = c.execute("UPDATE task_queue SET status='queued',attempts=0,"
                            "run_at=? WHERE id IN (SELECT id FROM task_queue"
                            " WHERE status='failed' ORDER BY created_at LIMIT ?)",
                            (time.time(), int(limit))); c.commit()
            return cur.rowcount
    def list(self, limit: int = 50) -> list[dict]:
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            return [{**dict(r), "payload": json.loads(r["payload"]),
                     "result": json.loads(r["result"]) if r["result"] else None}
                    for r in c.execute("SELECT * FROM task_queue ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()]
    def claim_due(self) -> dict | None:
        now = time.time()
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            r = c.execute("SELECT * FROM task_queue WHERE status='queued' AND run_at<=? ORDER BY run_at LIMIT 1", (now,)).fetchone()
            if not r: return None
            c.execute("UPDATE task_queue SET status='running', attempts=attempts+1 WHERE id=?", (r["id"],)); c.commit()
            return {**dict(r), "payload": json.loads(r["payload"])}
    def finish(self, tid: str, result: dict, ok: bool = True,
               retry: bool = False, max_attempts: int = 3) -> str:
        """Chiude il task; con retry=True e tentativi rimasti lo riaccoda
        con backoff (30s, 60s, ...) invece di marcarlo fallito definitivo."""
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            row = c.execute("SELECT attempts FROM task_queue WHERE id=?", (tid,)).fetchone()
            attempts = int(row["attempts"]) if row else max_attempts
            if not ok and retry and attempts < max_attempts:
                run_at = time.time() + 30 * (2 ** (attempts - 1))
                c.execute("UPDATE task_queue SET status='queued',run_at=?,result=?"
                          " WHERE id=?", (run_at, json.dumps(result), tid))
                c.commit(); return "queued"
            status = "done" if ok else "failed"
            c.execute("UPDATE task_queue SET status=?, result=? WHERE id=?",
                      (status, json.dumps(result), tid)); c.commit()
            return status

class CloudWorker:
    """Worker sempre attivo sul server: routine, promemoria, agenti, notifiche."""
    def __init__(self, core, interval: float = 15.0):
        self.core, self.interval = core, interval
        self._stop = threading.Event(); self._thread: threading.Thread | None = None
    def start(self) -> None:
        if self._thread and self._thread.is_alive(): return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="jarvis-cloud-worker")
        self._thread.start()
    def stop(self) -> None: self._stop.set()
    def _flows(self):
        """SectionFlows dal core se il coordinatore lo ha collegato
        (core.sections), altrimenti costruito da workspace+queue+notifiche."""
        flows = getattr(self.core, "sections", None)
        if flows is not None:
            return flows
        workspace = getattr(self.core, "workspace", None)
        if workspace is None:
            return None
        if getattr(self, "_flows_cache", None) is None:
            notify = None
            notifications = getattr(self.core, "notifications", None)
            if notifications is not None:
                notify = lambda t, b, p=2: notifications.send(t, b, p)
            adapters = getattr(getattr(self.core, "integrations", None),
                               "adapters", None)
            if notifications is not None and adapters is not None \
                    and getattr(notifications, "adapters", None) is None:
                notifications.attach_adapters(adapters)
            self._flows_cache = workspace.flows(queue=self.core.queue,
                                                notify=notify, adapters=adapters)
        return self._flows_cache
    def run_once(self) -> dict:
        processed = []
        sections_tick = None
        flows = self._flows()
        if flows is not None:
            try:
                sections_tick = flows.tick()
            except Exception as exc:  # il tick sezioni non blocca la coda
                sections_tick = {"error": str(exc)}
        agent_due = None
        try:
            fn = getattr(self.core, 'process_agent_due', None)
            if fn is not None: agent_due = fn()
        except Exception as exc: agent_due = {'error': str(exc)}
        # Routine dovute -> coda
        for r in self.core.proactive.due_routines():
            self.core.queue.enqueue("routine", {"name": r["name"], "action": r["action"]})
            self.core.proactive.mark_routine_run(r["id"])
        while True:
            task = self.core.queue.claim_due()
            if not task: break
            try:
                result = self._execute(task)
                ok = bool(result.get("ok", True))
                status = self.core.queue.finish(task["id"], result, ok,
                                                retry=not ok)
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}; ok = False
                status = self.core.queue.finish(task["id"], result, False, retry=True)
            processed.append({"id": task["id"], "kind": task["kind"], "ok": ok,
                              "status": status})
            if status in ("done", "failed") and task["kind"] in ("agent", "routine", "chat"):
                notify_done = getattr(self.core.proactive, "notify_work_done", None)
                if notify_done is not None:
                    notify_done(f"{task['kind']} {task['id']}",
                                str(result.get("error") or "")[:200], ok=ok)
        notices = self.core.proactive.check_system()
        return {"processed": processed, "system_notices": notices,
                "sections_tick": sections_tick, "agent_due": agent_due}
    def _execute(self, task: dict) -> dict:
        kind, p = task["kind"], task["payload"]
        if kind == "agent":
            return self.core.agents.submit(p.get("agent","planning"), p.get("goal",""), wait=True)
        if kind == "reminder":
            return self.core.notifications.send(p.get("title","Promemoria JARVIS"), p.get("body",""), int(p.get("priority",2)))
        if kind == "routine":
            if p.get("action") == "system_check":
                return {"ok": True, "notices": self.core.proactive.check_system()}
            return self.core.agents.submit("planning", f"Esegui routine autorizzata: {p.get('name')} — {p.get('action')}", wait=True)
        if kind == "chat":
            return self.core.chat(p.get("text",""))
        if kind in ("automation", "sections_tick", "communication", "briefing"):
            flows = self._flows()
            if flows is None:
                return {"ok": False, "error": "SectionFlows non collegato (workspace assente)."}
            if kind == "automation":
                return flows.run_automation(int(p["automation_id"]),
                                            force=bool(p.get("force", True)))
            if kind == "sections_tick":
                return {"ok": True, **flows.tick()}
            if kind == "communication":
                if p.get("communication_id"):
                    flows.approve_communication(int(p["communication_id"]))
                return {"ok": True, "dispatched": flows.dispatch_communications()}
            briefing = flows.save_briefing()
            return {"ok": True, "briefing_id": briefing["item"]["id"],
                    "text": briefing["text"]}
        if kind == "approval":
            notify_approval = getattr(self.core.proactive,
                                      "notify_approval_needed", None)
            if notify_approval is not None:
                return {"ok": True, "notice": notify_approval(
                    p.get("title", "Decisione richiesta"), p.get("body", ""))}
            return self.core.notifications.send(
                "Approvazione richiesta", p.get("body", ""), 3)
        return {"ok": False, "error": f"Tipo attività sconosciuto: {kind}"}
    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try: self.run_once()
            except Exception: pass
