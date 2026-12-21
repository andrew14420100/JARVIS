"""Event Bus: comunicazione tipizzata tra sottosistemi JARVIS."""
from __future__ import annotations
import asyncio, threading, time, uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

@dataclass(slots=True)
class Event:
    type: str
    payload: dict[str, Any] = field(default_factory=dict)
    source: str = "core"
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    ts: float = field(default_factory=time.time)
    def as_dict(self): return {"id":self.id,"type":self.type,"source":self.source,"ts":self.ts,"payload":self.payload}

class EventBus:
    def __init__(self, history: int = 500):
        self._subs: dict[str, list[Callable[[Event], Any]]] = {}
        self._history: deque[Event] = deque(maxlen=history)
        self._lock = threading.RLock()
    def subscribe(self, event_type: str, handler: Callable[[Event], Any]) -> Callable[[], None]:
        with self._lock: self._subs.setdefault(event_type, []).append(handler)
        def unsub():
            with self._lock:
                if handler in self._subs.get(event_type, []): self._subs[event_type].remove(handler)
        return unsub
    def publish(self, event_type: str, payload: dict[str, Any] | None = None, source: str = "core") -> Event:
        ev = Event(event_type, payload or {}, source)
        with self._lock:
            self._history.append(ev)
            handlers = list(self._subs.get(event_type, [])) + list(self._subs.get("*", []))
        for h in handlers:
            try:
                r = h(ev)
                if asyncio.iscoroutine(r):
                    try: asyncio.get_running_loop().create_task(r)
                    except RuntimeError: asyncio.run(r)
            except Exception as exc:  # un subscriber rotto non ferma il bus
                with self._lock: self._history.append(Event("eventbus.handler_error", {"error": str(exc), "of": ev.id}, "eventbus"))
        return ev
    def history(self, limit: int = 100, event_type: str | None = None) -> list[dict]:
        with self._lock: items = list(self._history)
        if event_type: items = [e for e in items if e.type == event_type]
        return [e.as_dict() for e in items[-max(1, limit):]]
