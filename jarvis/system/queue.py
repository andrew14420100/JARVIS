"""Coda attività cloud + scheduler/worker: JARVIS lavora a dispositivi spenti.

Stati distinti e mai confusi: queued, running, awaiting_confirmation
(serve il sì di Andrea: non è completato, non viene ritentato da solo),
suspended (quota/provider: ripresa automatica a run_at), done, failed,
cancelled. Checkpoint per task e dedupe/idempotenza anche sugli stati
parcheggiati, così una ripresa non duplica il lavoro.
"""
from __future__ import annotations
import json, sqlite3, threading, time, uuid
from pathlib import Path
from typing import Any, Callable

QUEUE_STATUSES = ("queued", "running", "awaiting_confirmation", "suspended",
                  "done", "failed", "cancelled")
ACTIVE_STATUSES = ("queued", "running", "awaiting_confirmation", "suspended")


class TaskQueue:
    def __init__(self, db_path: str | Path = "data/jarvis_system.sqlite3",
                 clock: Callable[[], float] = time.time):
        self.path = Path(db_path); self._lock = threading.RLock()
        self._clock = clock
        if self.path.parent and str(self.path.parent) != "":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("""CREATE TABLE IF NOT EXISTS task_queue(
              id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
              run_at REAL NOT NULL, attempts INTEGER DEFAULT 0, result TEXT, created_at REAL NOT NULL)""")
            cols = {r[1] for r in c.execute("PRAGMA table_info(task_queue)")}
            if "dedupe_key" not in cols:  # migrazione additiva, dati preservati
                c.execute("ALTER TABLE task_queue ADD COLUMN dedupe_key TEXT")
            if "checkpoint" not in cols:
                c.execute("ALTER TABLE task_queue ADD COLUMN checkpoint TEXT")
            if "updated_at" not in cols:
                c.execute("ALTER TABLE task_queue ADD COLUMN updated_at REAL")
            # Dedupe anche su awaiting/suspended: parcheggiato != duplicabile.
            c.execute("DROP INDEX IF EXISTS idx_task_dedupe")
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_task_dedupe"
                      " ON task_queue(dedupe_key) WHERE dedupe_key IS NOT NULL"
                      " AND status IN ('queued','running','awaiting_confirmation','suspended')")
            c.commit()

    def _now(self) -> float:
        return float(self._clock())

    @staticmethod
    def _row(r) -> dict:
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        d["result"] = json.loads(d["result"]) if d.get("result") else None
        d["checkpoint"] = json.loads(d["checkpoint"]) if d.get("checkpoint") else None
        d["completed"] = d["status"] == "done"
        d["awaiting_confirmation"] = d["status"] == "awaiting_confirmation"
        return d

    def enqueue(self, kind: str, payload: dict, run_at: float | None = None,
                dedupe_key: str | None = None) -> dict:
        """Accoda; con dedupe_key (o payload.idempotency_key) un task attivo
        uguale non viene duplicato, anche se parcheggiato/sospeso."""
        when = run_at or self._now()
        dedupe_key = dedupe_key or (payload or {}).get("idempotency_key")
        with self._lock, sqlite3.connect(self.path) as c:
            if dedupe_key:
                c.row_factory = sqlite3.Row
                existing = c.execute(
                    "SELECT id,status,run_at FROM task_queue WHERE dedupe_key=?"
                    " AND status IN ('queued','running','awaiting_confirmation','suspended')",
                    (dedupe_key,)).fetchone()
                if existing:
                    return {"id": existing["id"], "kind": kind,
                            "status": existing["status"], "run_at": existing["run_at"],
                            "deduped": True, "completed": False,
                            "awaiting_confirmation":
                                existing["status"] == "awaiting_confirmation"}
            tid = uuid.uuid4().hex[:16]
            c.execute("INSERT INTO task_queue(id,kind,payload,run_at,created_at,dedupe_key,updated_at)"
                      " VALUES(?,?,?,?,?,?,?)",
                      (tid, kind, json.dumps(payload), when, self._now(),
                       dedupe_key, self._now()))
            c.commit()
        return {"id": tid, "kind": kind, "status": "queued", "run_at": when,
                "completed": False, "awaiting_confirmation": False}

    def get(self, tid: str) -> dict | None:
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            r = c.execute("SELECT * FROM task_queue WHERE id=?", (tid,)).fetchone()
            return self._row(r) if r else None

    def cancel(self, tid: str) -> bool:
        with self._lock, sqlite3.connect(self.path) as c:
            cur = c.execute("UPDATE task_queue SET status='cancelled',updated_at=?"
                            " WHERE id=? AND status IN ('queued','suspended',"
                            "'awaiting_confirmation')", (self._now(), tid)); c.commit()
            return cur.rowcount > 0

    def confirm(self, tid: str) -> dict:
        """Solo il sì esplicito di Andrea sblocca awaiting_confirmation."""
        with self._lock, sqlite3.connect(self.path) as c:
            cur = c.execute("UPDATE task_queue SET status='queued',run_at=?,updated_at=?"
                            " WHERE id=? AND status='awaiting_confirmation'",
                            (self._now(), self._now(), tid)); c.commit()
            changed = cur.rowcount > 0
        task = self.get(tid)
        return {"ok": changed, "task": task,
                "error": None if changed else
                "Task non in attesa di conferma (o inesistente)."}

    def resume_suspended(self, now: float | None = None) -> dict:
        """Sospesi dovuti (quota tornata) -> queued. Mai gli awaiting."""
        now = self._now() if now is None else now
        with self._lock, sqlite3.connect(self.path) as c:
            ids = [r[0] for r in c.execute(
                "SELECT id FROM task_queue WHERE status='suspended' AND run_at<=?",
                (now,)).fetchall()]
            c.execute("UPDATE task_queue SET status='queued',updated_at=?"
                      " WHERE status='suspended' AND run_at<=?", (now, now))
            c.commit()
        return {"resumed": ids, "count": len(ids)}

    def update_checkpoint(self, tid: str, checkpoint: dict) -> bool:
        """Checkpoint stato/contesto/piano/risultati parziali del task."""
        with self._lock, sqlite3.connect(self.path) as c:
            cur = c.execute("UPDATE task_queue SET checkpoint=?,updated_at=?"
                            " WHERE id=? AND status IN"
                            " ('queued','running','awaiting_confirmation','suspended')",
                            (json.dumps(checkpoint, ensure_ascii=False, default=str),
                             self._now(), tid)); c.commit()
            return cur.rowcount > 0

    def counts(self) -> dict:
        with self._lock, sqlite3.connect(self.path) as c:
            by = {r[0]: r[1] for r in c.execute(
                "SELECT status, COUNT(*) FROM task_queue GROUP BY status")}
        return {"by_status": by,
                "completed": by.get("done", 0),
                "awaiting_confirmation": by.get("awaiting_confirmation", 0),
                "suspended": by.get("suspended", 0)}

    def retry_failed(self, limit: int = 20) -> int:
        """Rimette in coda i falliti (tentativi azzerati), ritorna quanti.
        Gli awaiting_confirmation NON vengono toccati."""
        with self._lock, sqlite3.connect(self.path) as c:
            cur = c.execute("UPDATE task_queue SET status='queued',attempts=0,"
                            "run_at=?,updated_at=? WHERE id IN (SELECT id FROM task_queue"
                            " WHERE status='failed' ORDER BY created_at LIMIT ?)",
                            (self._now(), self._now(), int(limit))); c.commit()
            return cur.rowcount

    def list(self, limit: int = 50, status: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM task_queue", []
        if status:
            q += " WHERE status=?"; args.append(status)
        q += " ORDER BY created_at DESC LIMIT ?"; args.append(max(1, min(limit, 500)))
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            return [self._row(r) for r in c.execute(q, args).fetchall()]

    def claim_due(self) -> dict | None:
        """Claim atomico: solo queued dovuti (mai awaiting/suspended futuri)."""
        now = self._now()
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            for _ in range(5):
                r = c.execute("SELECT * FROM task_queue WHERE status='queued'"
                              " AND run_at<=? ORDER BY run_at LIMIT 1",
                              (now,)).fetchone()
                if not r:
                    return None
                cur = c.execute("UPDATE task_queue SET status='running',"
                                "attempts=attempts+1,updated_at=? WHERE id=?"
                                " AND status='queued'", (now, r["id"]))
                c.commit()
                if cur.rowcount:
                    task = self._row(r)
                    task["status"] = "running"
                    task["attempts"] = int(r["attempts"] or 0) + 1
                    return task
            return None

    def finish(self, tid: str, result: dict, ok: bool = True,
               retry: bool = False, max_attempts: int = 3) -> str:
        """Chiude/parcheggia il task.

        - needs_confirmation -> awaiting_confirmation (non completato, no retry)
        - suspended/queue_suggested con retry_after -> suspended a run_at
        - retry=True con tentativi rimasti -> queued con backoff
        - altrimenti done/failed. Un task già done non viene mai riaperto.
        """
        result = result or {}
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            row = c.execute("SELECT attempts,status FROM task_queue WHERE id=?",
                            (tid,)).fetchone()
            if row is None:
                return "failed"
            if row["status"] in ("done", "cancelled"):
                return row["status"]
            attempts = int(row["attempts"] or 0)
            now = self._now()
            if result.get("needs_confirmation") or \
                    result.get("status") == "awaiting_confirmation" or \
                    result.get("checkpoint_status") == "awaiting_confirmation":
                status, run_at = "awaiting_confirmation", None
            elif result.get("suspended") or result.get("checkpoint_status") == "suspended":
                delay = float(result.get("retry_after_seconds") if result.get("retry_after_seconds") is not None else 900)
                status, run_at = "suspended", now + max(0.0, delay)
            elif not ok and retry and attempts < max_attempts:
                status = "queued"
                run_at = now + 30 * (2 ** max(0, attempts - 1))
            else:
                status, run_at = ("done" if ok else "failed"), None
            if run_at is not None:
                c.execute("UPDATE task_queue SET status=?,run_at=?,result=?,updated_at=?"
                          " WHERE id=?", (status, run_at, json.dumps(result), now, tid))
            else:
                c.execute("UPDATE task_queue SET status=?,result=?,updated_at=?"
                          " WHERE id=?", (status, json.dumps(result), now, tid))
            c.commit()
            return status


class CloudWorker:
    """Worker sempre attivo sul server: routine, promemoria, agenti, notifiche,
    ripresa checkpoint sospesi e tick proattivo (briefing/anomalie)."""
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

    def _proactive_context(self) -> dict:
        """Dati reali per briefing/suggerimenti, se il core li espone.
        Cache 60s: il worker gira ogni ~15s, le aggregazioni non servono
        più spesso."""
        cached = getattr(self, "_ctx_cache", None)
        if cached and time.time() - cached[0] < 60:
            return cached[1]
        ctx: dict[str, Any] = {}
        flows = self._flows()
        if flows is not None:
            try:
                ctx["briefing"] = flows.office_briefing()
            except Exception:
                pass
            try:
                ctx["projects"] = flows.projects_overview()
            except Exception:
                pass
            try:
                ctx["automations"] = flows.automations_status()
            except Exception:
                pass
            try:
                ctx["tasks"] = flows.tasks_overview()
            except Exception:
                pass
        orchestrator = getattr(self.core, "orchestrator", None)
        if orchestrator is not None and hasattr(orchestrator, "incomplete_runs"):
            try:
                ctx["incomplete_runs"] = orchestrator.incomplete_runs()
            except Exception:
                pass
        providers = getattr(self.core, "providers", None)
        if providers is not None and hasattr(providers, "provider_health"):
            try:
                ctx["services"] = [h.as_dict() for h in providers.provider_health()]
            except Exception:
                pass
        ctx["queue"] = self.core.queue.counts() \
            if hasattr(self.core.queue, "counts") else {}
        self._ctx_cache = (time.time(), ctx)
        return ctx

    def run_once(self) -> dict:
        processed = []
        sections_tick = None
        flows = self._flows()
        if flows is not None:
            try:
                sections_tick = flows.tick()
            except Exception as exc:  # il tick sezioni non blocca la coda
                sections_tick = {"error": str(exc)}
        # Ripresa automatica: sospesi coda + checkpoint provider (quota tornata).
        resumed_queue = None
        try:
            resumed_queue = self.core.queue.resume_suspended()
        except Exception as exc:
            resumed_queue = {"error": str(exc)}
        resumed_checkpoints = None
        providers = getattr(self.core, "providers", None)
        if providers is not None and hasattr(providers, "resume_due_checkpoints"):
            try:
                resumed_checkpoints = providers.resume_due_checkpoints()
            except Exception as exc:
                resumed_checkpoints = {"error": str(exc)}
        # Tick proattivo persistente (briefing mattina/sera, anomalie, incompleti).
        proactive_tick = None
        tick_fn = getattr(self.core.proactive, "tick", None)
        if callable(tick_fn):
            try:
                proactive_tick = tick_fn(context=self._proactive_context())
            except TypeError:
                try:
                    proactive_tick = tick_fn()
                except Exception as exc:
                    proactive_tick = {"error": str(exc)}
            except Exception as exc:
                proactive_tick = {"error": str(exc)}
        agent_due = None
        try:
            fn = getattr(self.core, 'process_agent_due', None)
            if fn is not None: agent_due = fn()
        except Exception as exc: agent_due = {'error': str(exc)}
        # Routine dovute -> coda
        for r in self.core.proactive.due_routines():
            self.core.queue.enqueue("routine", {"name": r["name"], "action": r["action"]},
                                    dedupe_key=f"routine:{r['id']}:{int(time.time() // 60)}")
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
                              "status": status,
                              "completed": status == "done",
                              "awaiting_confirmation":
                                  status == "awaiting_confirmation"})
            # Notifiche distinte: completato != in attesa != sospeso.
            if task["kind"] in ("agent", "routine", "chat"):
                if status == "awaiting_confirmation":
                    fn = getattr(self.core.proactive, "notify_approval_needed", None)
                    if fn is not None:
                        fn(f"{task['kind']} {task['id']}",
                           "Serve la sua conferma per proseguire, signore.")
                elif status in ("done", "failed"):
                    notify_done = getattr(self.core.proactive, "notify_work_done", None)
                    if notify_done is not None:
                        notify_done(f"{task['kind']} {task['id']}",
                                    str(result.get("error") or "")[:200],
                                    ok=status == "done")
        notices = self.core.proactive.check_system()
        return {"processed": processed, "system_notices": notices,
                "sections_tick": sections_tick, "agent_due": agent_due,
                "resumed_queue": resumed_queue,
                "resumed_checkpoints": resumed_checkpoints,
                "proactive_tick": proactive_tick}
    def _execute(self, task: dict) -> dict:
        kind, p = task["kind"], task["payload"]
        if kind == "agent":
            return self.core.agents.submit(p.get("agent","planning"), p.get("goal",""), wait=True)
        if kind == "reminder":
            return self.core.notifications.send(p.get("title","Promemoria JARVIS"), p.get("body",""), int(p.get("priority",2)))
        if kind == "routine":
            if p.get("action") == "system_check":
                return {"ok": True, "notices": self.core.proactive.check_system()}
            if p.get("action") in ("briefing_morning", "briefing_evening", "briefing"):
                return self._briefing(p.get("action", "briefing"))
            return self.core.agents.submit("planning", f"Esegui routine autorizzata: {p.get('name')} — {p.get('action')}", wait=True)
        if kind == "chat":
            chat = getattr(self.core, "chat", None)
            if chat is None:
                return {"ok": False, "error": "core.chat non disponibile."}
            import inspect
            if "idempotency_key" in inspect.signature(chat).parameters:
                return chat(p.get("text", ""),
                            idempotency_key=p.get("idempotency_key"))
            return chat(p.get("text", ""))
        if kind in ("neural_resume", "provider_resume"):
            providers = getattr(self.core, "providers", None)
            if providers is None or not hasattr(providers, "resume_due_checkpoints"):
                return {"ok": False, "error": "ProviderRouter non collegato al worker."}
            out = providers.resume_due_checkpoints(limit=int(p.get("limit", 5)))
            return {"ok": True, **out}
        if kind in ("proactive_briefing", "briefing_morning", "briefing_evening"):
            return self._briefing(kind)
        if kind == "proactive_tick":
            tick_fn = getattr(self.core.proactive, "tick", None)
            if not callable(tick_fn):
                return {"ok": False, "error": "ProactiveEngine.tick non disponibile."}
            return {"ok": True, **tick_fn(context=self._proactive_context())}
        if kind in ("automation", "sections_tick", "communication", "briefing"):
            flows = self._flows()
            if flows is None:
                # Briefing proattivo anche senza sezioni collegate.
                if kind == "briefing":
                    return self._briefing("briefing")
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
                    p.get("title", "Decisione richiesta"), p.get("body", "")),
                    "awaiting_confirmation": True, "completed": False}
            return self.core.notifications.send(
                "Approvazione richiesta", p.get("body", ""), 3)
        return {"ok": False, "error": f"Tipo attività sconosciuto: {kind}"}

    def _briefing(self, kind: str) -> dict:
        which = "evening" if "evening" in kind else "morning"
        gen = getattr(self.core.proactive, "generate_briefing", None)
        if callable(gen):
            out = gen(which, context=self._proactive_context())
            return {"ok": True, "briefing": out}
        flows = self._flows()
        if flows is not None:
            briefing = flows.save_briefing()
            return {"ok": True, "briefing_id": briefing["item"]["id"],
                    "text": briefing["text"]}
        return {"ok": False, "error": "Briefing non disponibile: proattivo/sezioni non collegati."}

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try: self.run_once()
            except Exception: pass
