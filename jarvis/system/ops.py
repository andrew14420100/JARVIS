"""Operazioni H24: backup SQLite verificati, ripristino, monitoraggio, alert.

Progettato per server gratuito (Oracle Always Free): nessun servizio a
pagamento, backup locali su volume persistente con rotazione e checksum
SHA-256, restore verificato prima di toccare il database vivo, healthcheck
interno + istruzioni per uptime checker gratuito esterno (docs/COLLAUDO.md).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

import httpx
from .net import http_client


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _integrity_ok(path: Path) -> bool:
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as c:
            row = c.execute("PRAGMA integrity_check").fetchone()
        return bool(row and row[0] == "ok")
    except sqlite3.Error:
        return False


class BackupManager:
    """Backup online del DB SQLite (API backup, coerente anche a server acceso)."""

    def __init__(self, db_path: str | Path, backup_dir: str | Path | None = None,
                 keep: int | None = None):
        self.db_path = Path(db_path)
        self.dir = Path(backup_dir or os.environ.get(
            "JARVIS_BACKUP_DIR", str(self.db_path.parent / "backups")))
        self.dir.mkdir(parents=True, exist_ok=True)
        self.keep = keep or int(os.environ.get("JARVIS_BACKUP_KEEP", "14"))
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_result: dict | None = None

    def create(self, label: str = "auto") -> dict:
        with self._lock:
            stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
            name = f"jarvis-{stamp}-{label}.sqlite3"
            dest = self.dir / name
            if dest.exists():  # stesso secondo: non sovrascrivere mai un backup
                name = f"jarvis-{stamp}-{label}-{int(time.time() * 1000) % 100000}.sqlite3"
                dest = self.dir / name
            src = sqlite3.connect(self.db_path)
            try:
                dst = sqlite3.connect(dest)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            if not _integrity_ok(dest):
                dest.unlink(missing_ok=True)
                return {"ok": False, "error": "Backup creato ma integrity_check fallito: scartato."}
            digest = _sha256_file(dest)
            manifest = {"file": name, "sha256": digest, "bytes": dest.stat().st_size,
                        "created_at": time.time(), "label": label,
                        "source_db": self.db_path.name}
            (self.dir / (name + ".json")).write_text(
                json.dumps(manifest, indent=1), encoding="utf-8")
            rotated = self._rotate()
            self.last_result = {"ok": True, **manifest, "rotated_out": rotated}
            return dict(self.last_result)

    def _rotate(self) -> list[str]:
        backups = sorted(self.dir.glob("jarvis-*.sqlite3"),
                           key=lambda p: p.stat().st_mtime, reverse=True)
        removed = []
        for old in backups[self.keep:]:
            old.unlink(missing_ok=True)
            (self.dir / (old.name + ".json")).unlink(missing_ok=True)
            removed.append(old.name)
        return removed

    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("jarvis-*.sqlite3"),
                        key=lambda x: x.stat().st_mtime, reverse=True):
            meta = {}
            sidecar = self.dir / (p.name + ".json")
            if sidecar.is_file():
                try:
                    meta = json.loads(sidecar.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    meta = {}
            out.append({"file": p.name, "bytes": p.stat().st_size,
                        "modified_at": p.stat().st_mtime,
                        "sha256": meta.get("sha256"), "label": meta.get("label")})
        return out

    def verify(self, name: str) -> dict:
        path = self.dir / Path(name).name
        if not path.is_file():
            return {"ok": False, "error": f"Backup inesistente: {name}"}
        sidecar = self.dir / (path.name + ".json")
        expected = None
        if sidecar.is_file():
            try:
                expected = json.loads(sidecar.read_text(encoding="utf-8")).get("sha256")
            except (ValueError, OSError):
                expected = None
        actual = _sha256_file(path)
        return {"ok": _integrity_ok(path) and (expected is None or expected == actual),
                "file": path.name, "sha256": actual, "expected_sha256": expected,
                "integrity_ok": _integrity_ok(path)}

    def restore(self, name: str, target: str | Path | None = None) -> dict:
        """Ripristina solo dopo verifica checksum+integrità; prima salva lo stato attuale."""
        check = self.verify(name)
        if not check["ok"]:
            return {"ok": False, "error": "Verifica backup fallita: ripristino rifiutato.",
                    "verify": check}
        target_path = Path(target or self.db_path)
        with self._lock:
            pre = None
            if target_path.is_file() and target_path.resolve() == self.db_path.resolve():
                pre = self.create(label="pre-restore")
            src = sqlite3.connect(self.dir / Path(name).name)
            try:
                dst = sqlite3.connect(target_path)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
        return {"ok": _integrity_ok(target_path), "restored_from": Path(name).name,
                "target": str(target_path), "pre_restore_backup": (pre or {}).get("file"),
                "note": "Riavviare il core per ricaricare memoria e thread dal DB ripristinato."}

    def status(self) -> dict:
        items = self.list()
        last = items[0] if items else None
        age_h = round((time.time() - last["modified_at"]) / 3600, 2) if last else None
        return {"backup_dir": str(self.dir), "keep": self.keep, "count": len(items),
                "last_backup": last, "last_backup_age_hours": age_h,
                "interval_hours": float(os.environ.get("JARVIS_BACKUP_INTERVAL_HOURS", "24")),
                "scheduler_running": bool(self._thread and self._thread.is_alive()),
                "last_result": self.last_result}

    def start_scheduler(self, interval_hours: float | None = None,
                        initial_delay_seconds: float = 300.0) -> None:
        if self._thread and self._thread.is_alive():
            return
        interval = (interval_hours or float(
            os.environ.get("JARVIS_BACKUP_INTERVAL_HOURS", "24"))) * 3600

        def loop() -> None:
            if self._stop.wait(initial_delay_seconds):
                return
            while True:
                try:
                    self.create(label="auto")
                except Exception as exc:  # il backup non deve uccidere il core
                    self.last_result = {"ok": False, "error": str(exc)}
                if self._stop.wait(interval):
                    return

        self._thread = threading.Thread(target=loop, daemon=True, name="jarvis-backup")
        self._thread.start()

    def stop_scheduler(self) -> None:
        self._stop.set()


class OpsMonitor:
    """Stato H24: uptime, DB, disco, backup, avvisi; alert webhook opzionale gratuito."""

    def __init__(self, db_path: str | Path, backups: BackupManager, started_at: float):
        self.db_path = Path(db_path)
        self.backups = backups
        self.started_at = started_at
        self._last_alert_state: str | None = None

    def status(self, provider_warnings: list[str] | None = None) -> dict:
        disk = shutil.disk_usage(self.db_path.parent if self.db_path.parent.exists() else ".")
        backup = self.backups.status()
        problems: list[str] = []
        if not _integrity_ok(self.db_path):
            problems.append("integrity_check DB fallito")
        if disk.free < 512 * 1024 * 1024:
            problems.append("spazio disco sotto 512 MB")
        if backup["count"] == 0:
            problems.append("nessun backup presente")
        elif (backup["last_backup_age_hours"] or 0) > backup["interval_hours"] * 1.5:
            problems.append("ultimo backup troppo vecchio")
        problems.extend(provider_warnings or [])
        return {"ok": not problems, "problems": problems,
                "uptime_seconds": round(time.time() - self.started_at),
                "db_integrity_ok": _integrity_ok(self.db_path),
                "disk_free_gb": round(disk.free / 1e9, 2),
                "backup": backup,
                "external_uptime_check": (
                    "Configurare un checker gratuito (es. UptimeRobot free) su GET /healthz "
                    "ogni 5 minuti: vedi docs/COLLAUDO.md. Nessun costo, nessuna carta."),
                "alert_webhook_configured": bool(os.environ.get("JARVIS_ALERT_WEBHOOK_URL"))}

    def maybe_alert(self, provider_warnings: list[str] | None = None) -> dict:
        """Invia alert webhook solo al cambio di stato (niente spam, niente costi)."""
        status = self.status(provider_warnings)
        state = "ok" if status["ok"] else "problem:" + ";".join(status["problems"])
        url = os.environ.get("JARVIS_ALERT_WEBHOOK_URL", "")
        if not url or state == self._last_alert_state:
            return {"sent": False, "state": state}
        self._last_alert_state = state
        try:
            with http_client(timeout=10) as c:
                c.post(url, json={"text": f"JARVIS ops: {state}", "status": status})
            return {"sent": True, "state": state}
        except Exception as exc:
            return {"sent": False, "state": state, "error": str(exc)}
