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
    @property
    def dnd(self) -> bool: return bool(self.memory.get_setting("do_not_disturb", False))
    def set_dnd(self, enabled: bool) -> bool:
        self.memory.set_setting("do_not_disturb", bool(enabled)); return bool(enabled)
    def notify(self, title: str, body: str, priority: int = 2) -> dict:
        n = Notice(title, body, priority)
        n.delivered = (not self.dnd) or priority >= 4
        with self._lock: self.notices.append(n)
        if n.delivered: self.events.publish("proactive.notice", n.as_dict(), "proactive")
        return n.as_dict()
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
