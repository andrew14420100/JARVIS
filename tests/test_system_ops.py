"""Backup/monitoraggio/anti-addebito/modello emergenza: test reali su SQLite."""
import sqlite3
import time

from jarvis.system.cloud import DEFAULT_DAILY_REQUEST_BUDGETS, ProviderRouter, QuotaTracker
from jarvis.system.models import CATALOG
from jarvis.system.ops import BackupManager, OpsMonitor


def make_db(path):
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE t(v TEXT)")
        c.execute("INSERT INTO t VALUES('ricordo')")
        c.commit()


def test_backup_checksum_rotazione_restore(tmp_path):
    db = tmp_path / "jarvis.sqlite3"
    make_db(db)
    bm = BackupManager(db, tmp_path / "backups", keep=2)
    first = bm.create("test")
    assert first["ok"] and first["sha256"]
    assert bm.verify(first["file"])["ok"]
    for _ in range(3):
        time.sleep(0.01)
        bm.create("test")
    assert len(bm.list()) == 2  # rotazione
    # corrompi il DB vivo, poi ripristina
    with sqlite3.connect(db) as c:
        c.execute("UPDATE t SET v='perso'")
        c.commit()
    out = bm.restore(bm.list()[0]["file"])
    assert out["ok"] and out["pre_restore_backup"]
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT v FROM t").fetchone()[0] == "ricordo"


def test_restore_rifiuta_backup_corrotto(tmp_path):
    db = tmp_path / "jarvis.sqlite3"
    make_db(db)
    bm = BackupManager(db, tmp_path / "backups")
    made = bm.create("test")
    path = tmp_path / "backups" / made["file"]
    path.write_bytes(path.read_bytes() + b"corruzione")
    assert bm.verify(made["file"])["ok"] is False
    assert bm.restore(made["file"])["ok"] is False


def test_ops_status_segnala_backup_mancante(tmp_path):
    db = tmp_path / "jarvis.sqlite3"
    make_db(db)
    bm = BackupManager(db, tmp_path / "backups")
    ops = OpsMonitor(db, bm, time.time())
    assert ops.status()["ok"] is False
    bm.create("test")
    assert not any("backup" in p for p in ops.status()["problems"])


def test_modello_emergenza_in_catalogo():
    emergency = [m for m in CATALOG if m.id == "qwen25-05b-emergency"]
    assert emergency and emergency[0].size < 600_000_000
    assert len(emergency[0].sha256) == 64


def test_budget_anti_addebito_di_serie(tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_BUDGET_OPENROUTER_FREE_REQUESTS", raising=False)

    class Local:
        def available_models(self):
            return []

        def chat(self, messages, text_for_route=""):
            return {"ok": False, "error": "no"}

    router = ProviderRouter(Local(), QuotaTracker(tmp_path / "q.sqlite3"))
    status = router.status()
    assert status["anti_charge"]["paid_providers_enabled"] is False
    openrouter = [p for p in status["providers"] if p["name"] == "openrouter-free"][0]
    assert openrouter["budget"]["requests"]["limit"] == DEFAULT_DAILY_REQUEST_BUDGETS["openrouter-free"]
    cohere = [p for p in status["providers"] if p["name"] == "cohere-trial"][0]
    assert cohere["enabled"] is False  # trial solo opt-in
