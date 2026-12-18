#!/usr/bin/env python3
"""Read-only environment check for NOVA AI Studios.

Verifies the Python version, Flask import, data directory, database
reachability and schema version. Performs no writes and no network calls.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from nova.config import build_config  # noqa: E402

OK = "[ok]  "
WARN = "[warn]"
FAIL = "[fail]"


def main() -> int:
    failures = 0
    print("NOVA AI Studios environment check")
    print(f"Python: {sys.version.split()[0]}")
    if sys.version_info < (3, 10):
        print(f"{FAIL} Python 3.10+ is required")
        failures += 1
    else:
        print(f"{OK} Python version supported")

    try:
        import flask  # noqa: F401
        from importlib.metadata import version

        print(f"{OK} Flask {version('flask')}")
    except Exception as exc:  # noqa: BLE001
        print(f"{FAIL} Flask import failed: {exc}")
        failures += 1

    config = build_config()
    data_dir = Path(config["DATA_DIR"])
    db_path = Path(config["DB_PATH"])
    print(f"{'ok' if data_dir.exists() else 'warn':<6} data dir: {data_dir}")
    if not data_dir.exists():
        print(f"{WARN} data directory does not exist yet; it is created on first run")

    if not db_path.exists():
        print(f"{WARN} database does not exist yet: {db_path}")
        print("       Start the app once with `python run.py`.")
    else:
        try:
            connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
                tables = connection.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
                ).fetchone()[0]
            finally:
                connection.close()
            print(f"{OK} database reachable ({tables} tables, schema v{version})")
            if integrity != "ok":
                print(f"{FAIL} integrity check: {integrity}")
                failures += 1
            else:
                print(f"{OK} integrity check: ok")
        except Exception as exc:  # noqa: BLE001
            print(f"{FAIL} database error: {exc}")
            failures += 1

    print(f"{OK if not failures else FAIL} done ({failures} problem(s))")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
