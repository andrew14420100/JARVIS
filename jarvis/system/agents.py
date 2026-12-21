"""Agent System: agenti operativi con tool, orchestratore persistente, handoff.

I 10 ruoli legacy e i 13 agenti dell'organigramma (workspace) sono agenti veri:
ognuno con istruzioni, obiettivi e tool propri (configurati in organigramma o
di default per ruolo), non più prompt single-shot collassati su un legacy.
Ogni incarico è una run persistente dell'Orchestrator (checkpoint, lease,
retry, verifica deterministica, avviso fine lavoro); senza provider LLM il
planner deterministico dichiarato esegue le azioni concrete riconoscibili.
"""
from __future__ import annotations

import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .orchestrator import LearningStore, Orchestrator
from .tools import ToolRegistry

AGENT_DEFS = {
    "coding": "Codice, debug, repository, test.",
    "research": "Ricerca e confronto fonti.",
    "system": "Stato PC, processi, prestazioni reali.",
    "memory": "Ricordi, preferenze, progetti.",
    "security": "Permessi, conferme, audit, rischi.",
    "automation": "Routine e automazioni autorizzate.",
    "productivity": "Attività, promemoria, organizzazione.",
    "vision": "Schermo e immagini autorizzate.",
    "planning": "Piani e scomposizione problemi.",
    "diagnostics": "Diagnosi errori e recupero.",
}


class AgentSystem:
    def __init__(self, router, memory, security, events,
                 monitor_fn: Callable[[], dict],
                 max_parallel: int = 4, dedupe_window: float = 120.0,
                 chat_fn=None, workspace=None, notifications=None,
                 tools: ToolRegistry | None = None,
                 orchestrator: Orchestrator | None = None,
                 llm_available_fn: Callable[[], bool] | None = None):
        self.router, self.memory, self.security, self.events = \
            router, memory, security, events
        self.chat_fn = chat_fn  # ProviderRouter.chat: cloud gratuito -> locale
        self.monitor_fn = monitor_fn
        self.workspace = workspace
        self._lock = threading.RLock()
        self._seen: dict[str, float] = {}
        self.dedupe_window = dedupe_window
        self._pool = ThreadPoolExecutor(max_workers=max_parallel,
                                        thread_name_prefix="jarvis-agent")
        self.states = {name: {"state": "ready", "last_task": None,
                              "completed": 0, "failed": 0}
                       for name in AGENT_DEFS}
        # Tool + orchestratore: riusa quelli del Core o costruiscili sul DB memoria.
        db_path = getattr(memory, "path", "data/jarvis_system.sqlite3")
        notify_fn = notifications.send if notifications is not None else None
        self.tools = tools or ToolRegistry(
            db_path, memory=memory, workspace=workspace, security=security,
            notify_fn=notify_fn,
            autonomy_fn=(workspace.autonomy if workspace is not None else None))
        self.orchestrator = orchestrator or Orchestrator(
            db_path, self.tools, workspace=workspace, memory=memory,
            security=security, events=events, chat_fn=chat_fn,
            llm_available_fn=llm_available_fn,
            agent_profile_fn=self.profile, notify_fn=notify_fn)
        self.learnings = LearningStore(workspace) if workspace is not None else None
        # Planner dinamico: catalogo agenti reale (legacy + organigramma).
        self.orchestrator.agents_catalog_fn = self.catalog
        self.agent_memory = self.orchestrator.agent_memory

    # ------------------------------------------------------------- profili
    def profile(self, slug: str) -> dict | None:
        """Profilo completo: organigramma (istruzioni/tool propri) o ruolo legacy."""
        if self.workspace is not None:
            org = self.workspace.agent(slug)
            if org:
                return org
        if slug in AGENT_DEFS:
            return {"slug": slug, "name": slug, "role": AGENT_DEFS[slug],
                    "objectives": AGENT_DEFS[slug], "instructions": "",
                    "tools": [], "legacy_key": slug, "state": "ready"}
        return None

    def catalog(self) -> list[dict]:
        out = [{"name": n, "slug": n, "display_name": n, "role": r,
                "tools": sorted(self.tools.allowed_tools(n)), **self.states[n]}
               for n, r in AGENT_DEFS.items()]
        if self.workspace is not None:
            for a in self.workspace.agents():
                out.append({
                    "name": a["slug"], "slug": a["slug"],
                    "display_name": a["name"], "role": a["role"],
                    "objectives": a["objectives"],
                    "instructions": a["instructions"],
                    "legacy_key": a["legacy_key"],
                    "tools": sorted(self.tools.allowed_tools(a)),
                    "configured_tools": a["tools"],
                    "state": a["state"], "last_task": None,
                    "completed": 0, "failed": 0,
                    "tasks": a.get("tasks", 0), "errors": a.get("errors", 0)})
        return out

    # -------------------------------------------------------------- submit
    def submit(self, agent: str, goal: str, wait: bool = False,
               timeout: float = 180.0, run_at: float | None = None,
               idempotency_key: str | None = None,
               confirmation_token: str = "") -> dict:
        """Incarico persistente; con wait=True esegue subito e restituisce l'esito."""
        profile = self.profile(agent)
        if profile is None:
            return {"ok": False, "error": f"Agente sconosciuto: {agent}"}
        if not self.security.automations_enabled:
            return {"ok": False,
                    "error": "Kill switch attivo: automazioni e agenti fermi, signore."}
        if profile.get("state") == "suspended":
            return {"ok": False, "error": f"Agente {agent} sospeso, signore."}
        key = hashlib.sha256(f"{agent}:{goal.strip().lower()}".encode()).hexdigest()
        now = time.time()
        if not idempotency_key:
            with self._lock:
                if now - self._seen.get(key, 0) < self.dedupe_window:
                    return {"ok": False, "deduplicated": True,
                            "error": "Attività duplicata recente: non la rieseguo, signore."}
                self._seen[key] = now
        submitted = self.orchestrator.submit(
            agent, goal, run_at=run_at, idempotency_key=idempotency_key,
            confirmation_token=confirmation_token)
        if not submitted.get("ok"):
            return submitted
        run = submitted["run"]
        self._set_state(agent, "working", run["id"])
        self.events.publish("agent.task.started",
                            {"task": run["id"], "agent": agent}, "agents")
        if wait:
            fut = self._pool.submit(self.orchestrator.execute_run, run["id"])
            try:
                fut.result(timeout=timeout)
            except Exception as exc:
                self._set_state(agent, "ready")
                return {"ok": False, "error": str(exc),
                        "task": self._task_dict(run["id"])}
            run = self.orchestrator.get_run(run["id"])
            self._set_state(agent, "ready", completed=run["status"] == "completed")
            self.events.publish("agent.task.finished",
                                {"task": run["id"], "agent": agent,
                                 "status": run["status"]}, "agents")
            return {"ok": run["status"] == "completed",
                    "task": self._task_dict(run["id"], run),
                    "needs_confirmation": run["status"] == "awaiting_confirmation"}
        # Senza wait: esecuzione in background se dovuta, altrimenti resta in coda.
        if run["run_at"] <= now:
            self._pool.submit(self._run_background, run["id"], agent)
        else:
            self._set_state(agent, "ready")
        return {"ok": True, "task": self._task_dict(run["id"], run),
                "scheduled": run["run_at"] > now}

    def _run_background(self, run_id: str, agent: str) -> None:
        out = self.orchestrator.execute_run(run_id)
        run = out.get("run") or {}
        self._set_state(agent, "ready", completed=run.get("status") == "completed")
        self.events.publish("agent.task.finished",
                            {"task": run_id, "agent": agent,
                             "status": run.get("status")}, "agents")

    def _set_state(self, agent: str, state: str, task_id: str | None = None,
                   completed: bool | None = None) -> None:
        with self._lock:
            st = self.states.setdefault(
                agent, {"state": "ready", "last_task": None,
                        "completed": 0, "failed": 0})
            st["state"] = state
            if task_id:
                st["last_task"] = task_id
            if completed is not None:
                st["completed" if completed else "failed"] += 1
        if self.workspace is not None and self.workspace.agent(agent):
            try:
                self.workspace.set_agent_state(
                    agent, "working" if state == "working" else "ready")
                if completed is not None:
                    self.workspace.agent_event(
                        agent, "result" if completed else "error",
                        f"Run {task_id} {'completata' if completed else 'fallita'}")
            except Exception:
                pass

    def _task_dict(self, run_id: str, run: dict | None = None) -> dict:
        run = run or self.orchestrator.get_run(run_id)
        if run is None:
            return {"id": run_id, "status": "unknown", "result": None}
        status = {"queued": "queued", "working": "working",
                  "retry_wait": "queued", "awaiting_confirmation": "awaiting_confirmation",
                  "completed": "completed", "failed": "failed",
                  "cancelled": "failed"}.get(run["status"], run["status"])
        return {"id": run["id"], "agent": run["agent"], "goal": run["goal"],
                "status": status, "run_status": run["status"],
                "result": run.get("result"), "created": run["created_at"],
                "run_at": run["run_at"], "planner": run.get("planner", ""),
                "steps": run.get("steps", []), "messages": run.get("messages", [])}

    def run_parallel(self, jobs: list[dict], timeout: float = 240.0) -> dict:
        """Delega parallela tra agenti (thread pool), fallimenti dichiarati."""
        for job in jobs:
            if self.profile(job.get("agent", "")) is None:
                return {"ok": False, "error": f"Agente sconosciuto: {job.get('agent')}"}
        out = self.orchestrator.run_parallel(jobs)
        results = []
        for r in out["results"]:
            run = r.get("run")
            results.append({"ok": r.get("ok", False),
                            "task": self._task_dict(run["id"], run) if run else None,
                            "error": r.get("error")})
        return {"ok": out["ok"], "completed": out["completed"],
                "total": out["total"], "results": results,
                "synthesis_note": "Run parallele persistenti; i fallimenti restano dichiarati."}

    def list_tasks(self, limit: int = 50) -> list[dict]:
        """Task persistenti (sopravvivono al riavvio), più recenti prima."""
        return [self._task_dict(r["id"], {**r, "steps": [], "messages": []})
                for r in self.orchestrator.list_runs(limit)]

    def process_due(self) -> dict:
        """Esegue run dovute/scadute (scheduling + retry): chiamato dal worker."""
        return self.orchestrator.process_due()

    def context_for(self, agent: str, goal: str) -> str:
        """Contesto agente: istruzioni proprie, memoria/KG, auto-learning approvati."""
        profile = self.profile(agent) or {}
        parts = [f"Sei l'agente {agent} di JARVIS ({profile.get('role', '')}). "
                 f"Obiettivo: {goal}"]
        if profile.get("instructions"):
            parts.append(f"Istruzioni di Andrea per te: {profile['instructions']}")
        if agent in ("system", "diagnostics", "system-administrator"):
            parts.append(f"Dati hardware reali misurati ora: {self.monitor_fn()}")
        parts.append(self.orchestrator._context_for(agent, goal))
        parts.append("Rispondi in italiano, Lei/signore. Non inventare dati né azioni.")
        return "\n".join(p for p in parts if p)
