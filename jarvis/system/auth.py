"""Autenticazione: utenti/dispositivi, token hashati, revoca. Segreti fuori repo."""
from __future__ import annotations
import hashlib, secrets, sqlite3, threading, time
from pathlib import Path

class AuthStore:
    def __init__(self, db_path: str | Path = "data/jarvis_system.sqlite3"):
        self.path = Path(db_path); self._lock = threading.RLock()
        with self._lock, sqlite3.connect(self.path) as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS devices(
              id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
              token_hash TEXT NOT NULL, created_at REAL NOT NULL, last_seen REAL, revoked INTEGER DEFAULT 0);
            """); c.commit()
    @staticmethod
    def _hash(token: str) -> str: return hashlib.sha256(token.encode()).hexdigest()
    def register_device(self, name: str, kind: str = "windows") -> dict:
        token = secrets.token_urlsafe(32); did = secrets.token_hex(8)
        with self._lock, sqlite3.connect(self.path) as c:
            c.execute("INSERT INTO devices(id,name,kind,token_hash,created_at) VALUES(?,?,?,?,?)",
                      (did, name, kind, self._hash(token), time.time())); c.commit()
        return {"device_id": did, "name": name, "kind": kind, "token": token,
                "note": "Token mostrato una sola volta: salvarlo nel client, mai nel repo."}
    def verify(self, token: str) -> dict | None:
        if not token: return None
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            r = c.execute("SELECT * FROM devices WHERE token_hash=? AND revoked=0", (self._hash(token),)).fetchone()
            if r: c.execute("UPDATE devices SET last_seen=? WHERE id=?", (time.time(), r["id"])); c.commit()
        return dict(r) if r else None
    def revoke(self, device_id: str) -> bool:
        with self._lock, sqlite3.connect(self.path) as c:
            cur = c.execute("UPDATE devices SET revoked=1 WHERE id=?", (device_id,)); c.commit()
            return cur.rowcount > 0
    def devices(self) -> list[dict]:
        with self._lock, sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            return [{k: r[k] for k in ("id","name","kind","created_at","last_seen","revoked")}
                    for r in c.execute("SELECT * FROM devices ORDER BY created_at").fetchall()]
