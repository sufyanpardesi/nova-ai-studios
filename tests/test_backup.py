"""Verified backup tests."""

from __future__ import annotations

import json
import sqlite3
import unittest
from pathlib import Path

from nova.db import backup_database
from tests.common import NovaTestCase


class BackupTests(NovaTestCase):
    def test_backup_is_verified_and_never_overwrites(self):
        self.register()
        backup_dir = Path(self.tmp) / "backups"
        first = backup_database(self.app.config["DB_PATH"], backup_dir, label="test")
        self.assertTrue(first.exists())
        self.assertTrue(first.with_suffix(".json").exists())
        self.assertEqual(first.stat().st_mode & 0o777, 0o600)

        meta = json.loads(first.with_suffix(".json").read_text())
        self.assertEqual(meta["integrity"], "ok")
        self.assertGreaterEqual(meta["row_counts"]["users"], 1)
        self.assertGreaterEqual(meta["row_counts"]["sessions"], 1)

        verify = sqlite3.connect(f"file:{first}?mode=ro", uri=True)
        try:
            self.assertEqual(verify.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(
                verify.execute("SELECT email FROM users").fetchone()[0],
                "creator@example.com",
            )
        finally:
            verify.close()

        second = backup_database(self.app.config["DB_PATH"], backup_dir, label="test")
        self.assertNotEqual(first, second)
        self.assertTrue(first.exists(), "existing backup must not be deleted")
        self.assertTrue(second.exists())
        self.assertEqual(len(list(backup_dir.glob("nova-*.db"))), 2)

    def test_backup_missing_database_raises(self):
        with self.assertRaises(FileNotFoundError):
            backup_database(Path(self.tmp) / "missing.db", Path(self.tmp) / "backups")


if __name__ == "__main__":
    unittest.main()
