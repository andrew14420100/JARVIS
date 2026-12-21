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
            c.commit()
    def enqueue(self, kind: str, payload: dict, run_at: float | None = None) -> dict:
        tid = uuid.uuid4().hex[:16]
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("INSERT INTO task_queue(id,kind,payload,run_at,created_at) VALUES(?,?,?,?,?)",
                      (tid, kind, json.dumps(payload), run_at or time.time(), time.time())); c.commit()
        return {"id": tid, "kind": kind, "status": "queued", "run_at": run_at or time.time()}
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
    def finish(self, tid: str, result: dict, ok: bool = True) -> None:
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("UPDATE task_queue SET status=?, result=? WHERE id=?",
                      ("done" if ok else "failed", json.dumps(result), tid)); c.commit()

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
    def run_once(self) -> dict:
        processed = []
        # Routine dovute -> coda
        for r in self.core.proactive.due_routines():
            self.core.queue.enqueue("routine", {"name": r["name"], "action": r["action"]})
            self.core.proactive.mark_routine_run(r["id"])
        while True:
            task = self.core.queue.claim_due()
            if not task: break
            try:
                result = self._execute(task); self.core.queue.finish(task["id"], result, bool(result.get("ok", True)))
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}; self.core.queue.finish(task["id"], result, False)
            processed.append({"id": task["id"], "kind": task["kind"], "ok": result.get("ok", True)})
        notices = self.core.proactive.check_system()
        return {"processed": processed, "system_notices": notices}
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
        return {"ok": False, "error": f"Tipo attività sconosciuto: {kind}"}
    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try: self.run_once()
            except Exception: pass
