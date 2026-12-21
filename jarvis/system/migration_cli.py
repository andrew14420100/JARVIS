"""CLI migrazione: export|verify|import (GCP -> Oracle), senza segreti in chiaro."""
from __future__ import annotations
import argparse, json, os
from .migration import export_bundle, import_bundle, verify_bundle

def main() -> int:
    p = argparse.ArgumentParser(prog="jarvis-migration")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export"); e.add_argument("--db", default=os.environ.get("JARVIS_DB", "data/jarvis_system.sqlite3"))
    e.add_argument("--out", default="jarvis-migration.tar.gz"); e.add_argument("--repo", default=".")
    v = sub.add_parser("verify"); v.add_argument("bundle")
    i = sub.add_parser("import"); i.add_argument("bundle")
    i.add_argument("--db", default=os.environ.get("JARVIS_DB", "data/jarvis_system.sqlite3"))
    i.add_argument("--restore-dir", default=".")
    a = p.parse_args()
    result = (export_bundle(a.db, a.out, repo_root=a.repo) if a.cmd == "export"
              else verify_bundle(a.bundle) if a.cmd == "verify"
              else import_bundle(a.bundle, a.db, restore_dir=a.restore_dir))
    print(json.dumps(result, indent=1, ensure_ascii=False, default=str))
    return 0 if result.get("ok") else 1

if __name__ == "__main__":
    raise SystemExit(main())
