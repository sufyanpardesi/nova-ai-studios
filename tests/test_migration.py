"""Versioned schema migration and backup-preservation tests."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from nova.db import SCHEMA_VERSION, init_db

V1_SCHEMA = """
CREATE TABLE users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    email_verified INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    password_changed_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE profiles (
    user_id TEXT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    display_name TEXT NOT NULL,
    bio TEXT NOT NULL DEFAULT '',
    locale TEXT NOT NULL DEFAULT 'en',
    timezone TEXT NOT NULL DEFAULT 'UTC',
    updated_at TEXT NOT NULL
);
CREATE TABLE user_settings (
    user_id TEXT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    theme TEXT NOT NULL DEFAULT 'dark',
    email_notifications INTEGER NOT NULL DEFAULT 0,
    default_upload_privacy TEXT NOT NULL DEFAULT 'private',
    updated_at TEXT NOT NULL
);
CREATE TABLE sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    ip_hash TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT ''
);
CREATE TABLE oauth_connections (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    provider_account_id TEXT NOT NULL,
    access_token_encrypted TEXT,
    refresh_token_encrypted TEXT,
    scopes TEXT NOT NULL DEFAULT '',
    expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (user_id, provider, provider_account_id)
);
CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT REFERENCES users (id) ON DELETE CASCADE,
    event TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    ip_hash TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="nova-migration-"))
        self.db_path = self.tmp / "nova.db"
        self.backups = self.tmp / "backups"
        connection = sqlite3.connect(self.db_path)
        try:
            connection.executescript(V1_SCHEMA)
            connection.execute(
                """INSERT INTO users
                   (id, email, password_hash, email_verified, status,
                    password_changed_at, created_at, updated_at)
                   VALUES ('usr_legacy', 'legacy@example.com', 'scrypt$legacy', 1,
                           'active', '2026-01-01T00:00:00+00:00',
                           '2026-01-01T00:00:00+00:00', '2026-01-02T00:00:00+00:00')"""
            )
            connection.execute(
                """INSERT INTO sessions
                   (id, user_id, token_hash, created_at, last_seen_at, expires_at)
                   VALUES ('ses_legacy', 'usr_legacy', 'hash_legacy',
                           '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00',
                           '2030-01-01T00:00:00+00:00')"""
            )
            connection.execute(
                """INSERT INTO audit_log (user_id, event, detail, created_at)
                   VALUES ('usr_legacy', 'account.created', 'legacy event',
                           '2026-01-01T00:00:00+00:00')"""
            )
            connection.execute("PRAGMA user_version = 1")
            connection.commit()
        finally:
            connection.close()

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def _columns(self, table: str) -> set[str]:
        connection = sqlite3.connect(self.db_path)
        try:
            return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        finally:
            connection.close()

    def test_v1_to_current_preserves_rows_and_backs_up_first(self):
        info = init_db(self.db_path, self.backups)
        self.assertEqual(info["version"], SCHEMA_VERSION)
        self.assertEqual(SCHEMA_VERSION, 7)
        self.assertIsNotNone(info["backup"])
        backup = Path(info["backup"])
        self.assertTrue(backup.exists())
        self.assertTrue(backup.with_suffix(".json").exists())

        verify = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
        try:
            self.assertEqual(verify.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(
                verify.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1
            )
            self.assertEqual(
                verify.execute("PRAGMA user_version").fetchone()[0], 1
            )
        finally:
            verify.close()

        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        try:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 7)
            user = connection.execute("SELECT * FROM users").fetchone()
            self.assertEqual(user["id"], "usr_legacy")
            self.assertEqual(user["email"], "legacy@example.com")
            self.assertEqual(user["password_auth_enabled"], 1)
            self.assertEqual(user["totp_enabled"], 0)
            self.assertEqual(user["totp_last_step"], 0)
            self.assertIsNotNone(user["email_verified_at"])
            # Phase 3/4/8 migrations also applied.
            tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("youtube_connect_states", tables)
            self.assertIn("youtube_pending_selections", tables)
            self.assertIn("channel_snapshots", tables)
            self.assertIn("project_reviews", tables)
            self.assertIn("upload_jobs", tables)
            sched_cols = {row[1] for row in connection.execute("PRAGMA table_info(schedules)")}
            upload_cols = {row[1] for row in connection.execute("PRAGMA table_info(uploads)")}
            self.assertIn("title", sched_cols)
            self.assertIn("updated_at", sched_cols)
            self.assertIn("destination", upload_cols)
            self.assertIn("tags", upload_cols)
            session = connection.execute("SELECT * FROM sessions").fetchone()
            self.assertEqual(session["auth_method"], "password")
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], 1
            )
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            for table in (
                "email_tokens",
                "login_challenges",
                "recovery_codes",
                "oauth_states",
                "rate_limit_events",
            ):
                self.assertIn(table, tables)
        finally:
            connection.close()

        # The migration is idempotent and must not create a second backup.
        again = init_db(self.db_path, self.backups)
        self.assertIsNone(again["backup"])
        self.assertEqual(again["version"], 7)

    def test_newer_schema_is_refused(self):
        connection = sqlite3.connect(self.db_path)
        try:
            connection.execute("PRAGMA user_version = 99")
            connection.commit()
        finally:
            connection.close()
        with self.assertRaises(RuntimeError):
            init_db(self.db_path, self.backups)

    def test_backups_are_additive_and_never_overwritten(self):
        first = init_db(self.db_path, self.backups)["backup"]
        # A second, independent database with the same v1 content gets its own file.
        other = self.tmp / "second.db"
        connection = sqlite3.connect(other)
        connection.executescript(V1_SCHEMA)
        connection.execute("PRAGMA user_version = 1")
        connection.commit()
        connection.close()
        second = init_db(other, self.backups)["backup"]
        self.assertNotEqual(first, second)
        self.assertTrue(Path(first).exists())
        self.assertTrue(Path(second).exists())

    def test_fresh_database_is_current_without_backup(self):
        fresh = self.tmp / "fresh.db"
        info = init_db(fresh, self.backups)
        self.assertEqual(info["version"], 7)
        self.assertFalse(info["backup"] and os.path.exists(info["backup"]))
        self.assertIn("totp_secret", self._columns_for(fresh, "users"))

    @staticmethod
    def _columns_for(db_path: Path, table: str) -> set[str]:
        connection = sqlite3.connect(db_path)
        try:
            return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
