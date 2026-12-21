"""Proattività: priorità, Non disturbare, routine pianificate, avvisi da dati reali."""
from __future__ import annotations
import threading, time
from dataclasses import dataclass, field
from typing import Any, Callable

@dataclass(slots=True)
class Notice:
    title: str; body: str; priority: int = 2; ts: float = field(default_factory=time.time); delivered: bool = False
    def as_dict(self): return {"title":self.title,"body":self.body,"priority":self.priority,"ts":self.ts,"delivered":self.delivered}

class ProactiveEngine:
    def __init__(self, memory, events, monitor_fn: Callable[[], dict]):
        self.memory, self.events, self.monitor_fn = memory, events, monitor_fn
        self.notices: list[Notice] = []; self._lock = threading.RLock()
        self._last_by_key: dict[str, float] = {}
        self.flows = None  # SectionFlows collegato dal coordinatore/worker
    @property
    def dnd(self) -> bool: return bool(self.memory.get_setting("do_not_disturb", False))
    def set_dnd(self, enabled: bool) -> bool:
        self.memory.set_setting("do_not_disturb", bool(enabled)); return bool(enabled)
    def notify(self, title: str, body: str, priority: int = 2,
               key: str | None = None, cooldown_seconds: float = 0) -> dict:
        """Avviso con dedupe opzionale: stessa chiave entro il cooldown = soppresso."""
        now = time.time()
        if key and cooldown_seconds > 0:
            with self._lock:
                if now - self._last_by_key.get(key, 0) < cooldown_seconds:
                    return {"title": title, "body": body, "priority": priority,
                            "ts": now, "delivered": False, "suppressed": True}
                self._last_by_key[key] = now
        n = Notice(title, body, priority)
        n.delivered = (not self.dnd) or priority >= 4
        with self._lock: self.notices.append(n)
        if n.delivered: self.events.publish("proactive.notice", n.as_dict(), "proactive")
        return n.as_dict()
    # --- avvisi di fine lavoro / approvazioni (modulo B) ---
    def notify_work_done(self, title: str, detail: str = "", ok: bool = True) -> dict:
        return self.notify(f"{'Lavoro completato' if ok else 'Lavoro fallito'}: {title}",
                           detail or ("Fatto, signore." if ok else "Serve la sua attenzione, signore."),
                           2 if ok else 4,
                           key=f"work-done:{title}", cooldown_seconds=60)
    def notify_approval_needed(self, title: str, detail: str = "") -> dict:
        return self.notify(f"Approvazione richiesta: {title}",
                           detail or "In attesa della sua decisione, signore.", 3,
                           key=f"approval:{title}", cooldown_seconds=300)
    def attach_flows(self, flows) -> None:
        """Collega i flussi di sezione (automazioni/scadenze/comunicazioni)."""
        self.flows = flows
    def run_sections_tick(self, now: float | None = None) -> dict:
        """Giro scheduler sezioni; onesto se i flussi non sono collegati."""
        if self.flows is None:
            return {"ok": False, "error": "SectionFlows non collegato a ProactiveEngine."}
        result = self.flows.tick(now)
        return {"ok": True, **result}
    def check_system(self) -> list[dict]:
        s = self.monitor_fn(); out = []
        if s["ram"]["percent"] >= 92: out.append(self.notify("Memoria elevata", f"RAM al {s['ram']['percent']:.0f}%, signore.", 3))
        if s["cpu"]["percent"] >= 95: out.append(self.notify("CPU sotto carico", f"CPU al {s['cpu']['percent']:.0f}%, signore.", 3))
        for d in s["disks"]:
            if d["percent"] >= 95: out.append(self.notify("Disco quasi pieno", f"{d['mount']} al {d['percent']:.0f}%, signore.", 3))
        gpu = s["gpu"]
        if gpu.get("available") and (gpu.get("temp_c") or 0) >= 88:
            out.append(self.notify("GPU calda", f"{gpu['name']} a {gpu['temp_c']:.0f}°C, signore.", 4))
        return out
    def list_notices(self, limit: int = 50) -> list[dict]:
        with self._lock: return [n.as_dict() for n in self.notices[-limit:]][::-1]
    # routine persistenti (schedule: 'daily HH:MM' oppure 'every:<minuti>')
    def add_routine(self, name: str, schedule: str, action: str) -> dict:
        with self.memory._lock, self.memory._con() as c:
            cur = c.execute("INSERT INTO routines(name,schedule,action) VALUES(?,?,?)", (name,schedule,action)); c.commit()
            return {"id": int(cur.lastrowid), "name": name, "schedule": schedule, "action": action, "enabled": True}
    def routines(self) -> list[dict]:
        with self.memory._lock, self.memory._con() as c:
            return [{"id":r["id"],"name":r["name"],"schedule":r["schedule"],"action":r["action"],
                     "enabled":bool(r["enabled"]),"last_run":r["last_run"]}
                    for r in c.execute("SELECT * FROM routines ORDER BY id").fetchall()]
    def due_routines(self, now: float | None = None) -> list[dict]:
        now = now or time.time(); due = []
        for r in self.routines():
            if not r["enabled"]: continue
            sched = r["schedule"].strip()
            if sched.startswith("every:"):
                minutes = float(sched.split(":",1)[1] or 60)
                if not r["last_run"] or now - r["last_run"] >= minutes*60: due.append(r)
            elif sched.startswith("daily "):
                hhmm = time.strftime("%H:%M", time.localtime(now))
                if hhmm == sched[6:].strip() and (not r["last_run"] or now - r["last_run"] > 3600): due.append(r)
        return due
    def mark_routine_run(self, rid: int) -> None:
        with self.memory._lock, self.memory._con() as c:
            c.execute("UPDATE routines SET last_run=? WHERE id=?", (time.time(), rid)); c.commit()

    def run_due_routines(self, executor) -> list[dict]:
        """Esegue davvero le routine dovute tramite executor(routine)->dict.

        Marca last_run solo dopo l'esecuzione e notifica esito/fallimento:
        prima le routine venivano solo accodate dal worker.
        """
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
                        "ok": ok, "result": result})
        return out
