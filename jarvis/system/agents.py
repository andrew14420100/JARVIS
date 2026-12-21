"""Agent System: 10 agenti specializzati coordinati, anti-loop, verifica risultati.

Gli agenti ragionano tramite Provider Router cloud (rotazione gratuita) con fallback llama.cpp locale; senza modello
restituiscono un esito onesto 'model_unavailable', mai risposte simulate. Le azioni
passano sempre da Action Engine + Security (separazione ragionamento/esecuzione).
"""
from __future__ import annotations
import hashlib, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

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

@dataclass(slots=True)
class AgentTask:
    id: str; agent: str; goal: str; status: str = "queued"
    result: dict[str, Any] | None = None; created: float = field(default_factory=time.time)
    def as_dict(self): return {"id":self.id,"agent":self.agent,"goal":self.goal,"status":self.status,
                               "result":self.result,"created":self.created}

class AgentSystem:
    def __init__(self, router, memory, security, events, monitor_fn: Callable[[], dict],
                 max_parallel: int = 4, dedupe_window: float = 120.0, chat_fn=None):
        self.router, self.memory, self.security, self.events = router, memory, security, events
        self.chat_fn = chat_fn  # ProviderRouter.chat: cloud gratuito -> locale
        self.monitor_fn = monitor_fn
        self.tasks: dict[str, AgentTask] = {}; self._lock = threading.RLock()
        self._seen: dict[str, float] = {}; self.dedupe_window = dedupe_window
        self._pool = ThreadPoolExecutor(max_workers=max_parallel, thread_name_prefix="jarvis-agent")
        self.states = {name: {"state": "ready", "last_task": None, "completed": 0, "failed": 0}
                       for name in AGENT_DEFS}
    def catalog(self) -> list[dict]:
        return [{"name": n, "role": r, **self.states[n]} for n, r in AGENT_DEFS.items()]
    def submit(self, agent: str, goal: str, wait: bool = False, timeout: float = 180.0) -> dict:
        if agent not in AGENT_DEFS: return {"ok": False, "error": f"Agente sconosciuto: {agent}"}
        if not self.security.automations_enabled:
            return {"ok": False, "error": "Kill switch attivo: automazioni e agenti fermi, signore."}
        key = hashlib.sha256(f"{agent}:{goal.strip().lower()}".encode()).hexdigest()
        now = time.time()
        with self._lock:
            if now - self._seen.get(key, 0) < self.dedupe_window:
                return {"ok": False, "error": "Attività duplicata recente: non la rieseguo, signore.", "deduplicated": True}
            self._seen[key] = now
            task = AgentTask(uuid.uuid4().hex[:12], agent, goal)
            self.tasks[task.id] = task; self.states[agent]["state"] = "working"; self.states[agent]["last_task"] = task.id
        self.events.publish("agent.task.started", {"task": task.id, "agent": agent}, "agents")
        fut = self._pool.submit(self._run, task)
        if wait:
            try: fut.result(timeout=timeout)
            except Exception as exc: task.status = "failed"; task.result = {"ok": False, "error": str(exc)}
        return {"ok": True, "task": task.as_dict()}
    def _context(self, agent: str, goal: str) -> str:
        parts = [f"Sei l'agente {agent} di JARVIS ({AGENT_DEFS[agent]}). Obiettivo: {goal}"]
        if agent == "system" or agent == "diagnostics":
            parts.append(f"Dati hardware reali misurati ora: {self.monitor_fn()}")
        if agent in ("memory","planning","productivity","coding"):
            hits = self.memory.search(goal, limit=5)
            if hits: parts.append("Ricordi pertinenti reali: " + " | ".join(h["content"] for h in hits))
        if agent == "security":
            parts.append(f"Permessi correnti: {self.security.grants}; automazioni attive: {self.security.automations_enabled}")
        parts.append("Rispondi in italiano, rivolgendoti ad Andrea con Lei/signore. Non inventare dati né azioni eseguite.")
        return "\n".join(parts)
    def _run(self, task: AgentTask) -> None:
        try:
            msgs = [{"role":"user","content":self._context(task.agent, task.goal)}]
            task_map = {"coding":"coding","research":"research","planning":"planning",
                        "vision":"vision","productivity":"planning"}
            if self.chat_fn is not None:
                out = self.chat_fn(msgs, task.goal, task_map.get(task.agent, "reasoning"))
            else:
                out = self.router.chat(msgs, text_for_route=task.goal)
            verified = bool(out.get("ok") and (out.get("content") or "").strip())
            task.result = {**out, "verified": verified,
                           "verification": "Risposta modello non vuota; nessuna azione eseguita dall'agente." if verified
                                           else "Non verificato: modello non disponibile o risposta vuota."}
            task.status = "completed" if verified else "failed"
        except Exception as exc:
            task.status = "failed"; task.result = {"ok": False, "error": str(exc), "verified": False}
        with self._lock:
            st = self.states[task.agent]; st["state"] = "ready"
            st["completed" if task.status == "completed" else "failed"] += 1
        self.security.audit(f"agent.{task.agent}", task.status, {"task": task.id, "goal": task.goal[:160]})
        self.events.publish("agent.task.finished", {"task": task.id, "agent": task.agent, "status": task.status}, "agents")
    def run_parallel(self, jobs: list[dict], timeout: float = 240.0) -> dict:
        """Scompone tra agenti e confronta: restituisce tutti gli esiti, senza nascondere i fallimenti."""
        submitted = [self.submit(j["agent"], j["goal"], wait=False) for j in jobs[:8]]
        deadline = time.time() + timeout; results = []
        for s in submitted:
            if not s.get("ok"): results.append(s); continue
            tid = s["task"]["id"]
            while time.time() < deadline and self.tasks[tid].status in ("queued","working"): time.sleep(0.2)
            results.append({"ok": self.tasks[tid].status == "completed", "task": self.tasks[tid].as_dict()})
        ok = [r for r in results if r.get("ok")]
        return {"ok": bool(ok), "completed": len(ok), "total": len(results), "results": results,
                "synthesis_note": "Esiti confrontati dal Core; i fallimenti restano dichiarati."}
    def list_tasks(self, limit: int = 50) -> list[dict]:
        with self._lock: items = sorted(self.tasks.values(), key=lambda t: t.created, reverse=True)
        return [t.as_dict() for t in items[:limit]]
