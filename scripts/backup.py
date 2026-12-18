#!/usr/bin/env python3
"""Create a verified, timestamped backup of the NOVA database.

Usage:
    python scripts/backup.py                 # writes into data/backups
    python scripts/backup.py --label before-upgrade
    python scripts/backup.py --data-dir /path/to/data

The SQLite online backup API is used, then PRAGMA integrity_check runs against
the copy. Existing backups are never overwritten or deleted.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from nova.config import build_config  # noqa: E402
from nova.db import backup_database  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Back up the NOVA SQLite database")
    parser.add_argument("--data-dir", help="data directory (default: ./data)")
    parser.add_argument("--db", help="explicit database path")
    parser.add_argument("--label", default="manual", help="short label in the filename")
    args = parser.parse_args()

    overrides: dict = {}
    if args.data_dir:
        overrides["DATA_DIR"] = args.data_dir
    if args.db:
        overrides["DB_PATH"] = args.db
    config = build_config(overrides)

    db_path = Path(config["DB_PATH"])
    backup_dir = Path(config["DATA_DIR"]) / "backups"
    try:
        target = backup_database(db_path, backup_dir, label=args.label)
    except FileNotFoundError as exc:
        print(f"[backup] {exc}", file=sys.stderr)
        print("[backup] Start the application once to create the database.", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - report clearly, do not hide
        print(f"[backup] FAILED: {exc}", file=sys.stderr)
        return 2

    meta = target.with_suffix(".json")
    print(f"[backup] verified copy: {target}")
    print(f"[backup] metadata:     {meta}")
    print("[backup] integrity:    ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
