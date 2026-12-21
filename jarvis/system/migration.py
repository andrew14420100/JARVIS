"""Migrazione completa JARVIS tra cloud (GCP temporaneo -> Oracle).

Bundle tar.gz verificato SHA-256: database SQLite (memoria, conversazioni,
agenti, automazioni), configurazioni non segrete, template Asterisk/Ehiweb.
I segreti (password SIP, chiavi API, token) NON entrano mai in chiaro:
viene esportato solo l'elenco delle chiavi da reinserire sul server nuovo.
Import con verifica integrita' prima di toccare la destinazione e
pre-backup per rollback.
"""
from __future__ import annotations
import gzip, hashlib, io, json, os, re, sqlite3, tarfile, time
from pathlib import Path

SECRET_KEY = re.compile(r"(?i)(password|secret|token|api[_-]?key|pin|credential|private)")
SAFE_CONFIG_FILES = ["deploy/Caddyfile.example", "deploy/asterisk/pjsip-ehiweb.conf.template",
                     "deploy/asterisk/extensions.conf", "deploy/asterisk/fail2ban-jail.local",
                     "docker-compose.yml", ".env.example"]

def _sha(data: bytes) -> str: return hashlib.sha256(data).hexdigest()

def _integrity_ok(path: Path) -> bool:
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as c:
            return c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    except Exception:
        return False

def redacted_env(env: dict[str, str]) -> dict:
    """Config non segreta + elenco chiavi segrete da reinserire (mai valori)."""
    return {"values": {k: v for k, v in sorted(env.items()) if not SECRET_KEY.search(k)},
            "secret_keys_to_reinsert": sorted(k for k in env if SECRET_KEY.search(k))}

def export_bundle(db_path, out_path, *, repo_root=".", env=None, label="gcp-to-oracle") -> dict:
    db_path, out_path, repo_root = Path(db_path), Path(out_path), Path(repo_root)
    if not db_path.is_file() or not _integrity_ok(db_path):
        return {"ok": False, "error": "DB sorgente assente o integrity_check fallito"}
    # Copia coerente online del DB
    tmp_db = out_path.with_suffix(".db.tmp")
    src, dst = sqlite3.connect(db_path), sqlite3.connect(tmp_db)
    try: src.backup(dst)
    finally: dst.close(); src.close()
    files: dict[str, bytes] = {"data/jarvis_system.sqlite3": tmp_db.read_bytes()}
    tmp_db.unlink(missing_ok=True)
    files["config/env.redacted.json"] = json.dumps(
        redacted_env(env if env is not None else dict(os.environ)), indent=1).encode()
    for rel in SAFE_CONFIG_FILES:
        p = repo_root / rel
        if p.is_file(): files[f"config/{rel}"] = p.read_bytes()
    manifest = {"format": "jarvis-migration/1", "label": label, "created_at": time.time(),
                "files": {name: {"sha256": _sha(data), "bytes": len(data)}
                          for name, data in sorted(files.items())},
                "secrets_included": False,
                "note": "Reinserire segreti solo in .env sul server destinazione."}
    files["manifest.json"] = json.dumps(manifest, indent=1).encode()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out_path, "w:gz") as tar:
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo(name); info.size = len(data); info.mtime = int(time.time())
            tar.addfile(info, io.BytesIO(data))
    return {"ok": True, "bundle": str(out_path), "sha256": _sha(out_path.read_bytes()),
            "bytes": out_path.stat().st_size, "manifest": manifest}

def verify_bundle(bundle_path) -> dict:
    bundle_path = Path(bundle_path)
    try:
        with gzip.open(bundle_path, "rb") as gz:
            while gz.read(1024*1024): pass  # CRC gzip: manomissioni rifiutate
        with tarfile.open(bundle_path, "r:gz") as tar:
            members = {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}
    except Exception as exc:
        return {"ok": False, "error": f"Bundle illeggibile: {exc}"}
    # Anti path-traversal e segreti in chiaro
    if any(n.startswith("/") or ".." in Path(n).parts for n in members):
        return {"ok": False, "error": "Percorsi non sicuri nel bundle"}
    try: manifest = json.loads(members["manifest.json"])
    except Exception: return {"ok": False, "error": "manifest.json assente/illeggibile"}
    for name, meta in manifest.get("files", {}).items():
        data = members.get(name)
        if data is None or _sha(data) != meta["sha256"] or len(data) != meta["bytes"]:
            return {"ok": False, "error": f"Checksum fallito: {name}"}
    env = json.loads(members.get("config/env.redacted.json", b"{}"))
    leaked = [k for k in env.get("values", {}) if SECRET_KEY.search(k)]
    if leaked: return {"ok": False, "error": f"Segreti in chiaro nel bundle: {leaked}"}
    return {"ok": True, "manifest": manifest, "files": sorted(members)}

def import_bundle(bundle_path, target_db, *, restore_dir=None) -> dict:
    """Ripristina DB + config in ambiente pulito; pre-backup = rollback."""
    check = verify_bundle(bundle_path)
    if not check["ok"]: return check
    target_db = Path(target_db); target_db.parent.mkdir(parents=True, exist_ok=True)
    pre = None
    if target_db.is_file():
        pre = target_db.with_name(target_db.name + f".pre-migration-{int(time.time())}")
        src, dst = sqlite3.connect(target_db), sqlite3.connect(pre)
        try: src.backup(dst)
        finally: dst.close(); src.close()
    with tarfile.open(bundle_path, "r:gz") as tar:
        db_bytes = tar.extractfile("data/jarvis_system.sqlite3").read()
        config = {m.name: tar.extractfile(m).read() for m in tar.getmembers()
                  if m.isfile() and m.name.startswith("config/")}
    tmp = target_db.with_suffix(".import.tmp"); tmp.write_bytes(db_bytes)
    if not _integrity_ok(tmp):
        tmp.unlink(missing_ok=True)
        return {"ok": False, "error": "DB importato non integro: destinazione intatta",
                "rollback_backup": str(pre) if pre else None}
    os.replace(tmp, target_db)
    written = []
    if restore_dir:
        root = Path(restore_dir)
        for name, data in config.items():
            dest = root / name.removeprefix("config/"); dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data); written.append(str(dest))
    counts = {}
    with sqlite3.connect(f"file:{target_db}?mode=ro", uri=True) as c:
        for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            counts[t] = c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
    return {"ok": True, "target_db": str(target_db), "integrity_ok": _integrity_ok(target_db),
            "table_rows": counts, "config_restored": written,
            "rollback_backup": str(pre) if pre else None,
            "secret_keys_to_reinsert": json.loads(
                config.get("config/env.redacted.json", b"{}")).get("secret_keys_to_reinsert", [])}
