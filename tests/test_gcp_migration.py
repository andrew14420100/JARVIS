import sqlite3, tarfile
from jarvis.system.gcp_credit import credit_status, THRESHOLDS_USD
from jarvis.system.migration import export_bundle, import_bundle, verify_bundle, redacted_env

def _db(path):
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE memories(id INTEGER, content TEXT)")
        c.execute("CREATE TABLE conv_messages(id INTEGER, content TEXT)")
        c.execute("CREATE TABLE agents(id INTEGER, name TEXT)")
        c.execute("CREATE TABLE automations(id INTEGER, name TEXT)")
        c.executemany("INSERT INTO memories VALUES(?,?)", [(1, "preferenza Andrea")])
        c.executemany("INSERT INTO conv_messages VALUES(?,?)", [(1, "Buongiorno signore")])
        c.executemany("INSERT INTO agents VALUES(?,?)", [(1, "Coding")])
        c.executemany("INSERT INTO automations VALUES(?,?)", [(1, "backup")])

def test_migration_roundtrip_clean_env_no_secrets(tmp_path):
    src = tmp_path / "src.sqlite3"; _db(src)
    bundle = tmp_path / "bundle.tar.gz"
    env = {"SIP_PASSWORD": "segreta", "GROQ_API_KEY": "k", "SIP_SERVER": "sip.vivavox.it"}
    out = export_bundle(src, bundle, repo_root=".", env=env)
    assert out["ok"] and out["manifest"]["secrets_included"] is False
    with tarfile.open(bundle) as tar:
        blob = b"".join(tar.extractfile(m).read() for m in tar.getmembers() if m.isfile())
    assert b"segreta" not in blob
    assert verify_bundle(bundle)["ok"]
    target = tmp_path / "oracle" / "jarvis_system.sqlite3"
    res = import_bundle(bundle, target, restore_dir=tmp_path / "oracle")
    assert res["ok"] and res["integrity_ok"]
    assert res["table_rows"]["memories"] == 1 and res["table_rows"]["agents"] == 1
    assert res["table_rows"]["conv_messages"] == 1 and res["table_rows"]["automations"] == 1
    assert "SIP_PASSWORD" in res["secret_keys_to_reinsert"]
    # Secondo import: pre-backup rollback creato
    res2 = import_bundle(bundle, target, restore_dir=tmp_path / "oracle")
    assert res2["ok"] and res2["rollback_backup"]

def test_tampered_bundle_rejected(tmp_path):
    src = tmp_path / "src.sqlite3"; _db(src)
    bundle = tmp_path / "b.tar.gz"; export_bundle(src, bundle, repo_root=".", env={})
    data = bytearray(bundle.read_bytes()); data[-30] ^= 0xFF; bundle.write_bytes(data)
    assert not verify_bundle(bundle)["ok"]

def test_redacted_env():
    r = redacted_env({"A_TOKEN": "x", "SIP_SERVER": "sip.vivavox.it"})
    assert r["values"] == {"SIP_SERVER": "sip.vivavox.it"}
    assert r["secret_keys_to_reinsert"] == ["A_TOKEN"]

def test_credit_within_trial_and_protective_stop():
    start = 1_700_000_000
    s = credit_status(trial_start_ts=start, now=start + 90 * 86400)
    assert s["within_credit"] and s["projected_trial_total_usd"] < 120
    assert not s["protective_stop"] and s["spent_is_estimate"]
    hot = credit_status(spent_usd=295)
    assert hot["protective_stop"] and hot["thresholds_crossed_usd"] == THRESHOLDS_USD
    assert hot["remaining_usd"] == 5.0
