"""Schema, ownership constraints and database foundation tests."""

from __future__ import annotations

import sqlite3
import unittest

from tests.common import NovaTestCase


class SchemaTests(NovaTestCase):
    def test_schema_version_and_core_tables(self):
        version = self.row("PRAGMA user_version")[0]
        self.assertEqual(version, 7)
        tables = {
            row["name"]
            for row in self.rows("SELECT name FROM sqlite_master WHERE type='table'")
        }
        expected = {
            "users", "profiles", "user_settings", "sessions", "oauth_connections",
            "studios", "channels", "channel_preferences", "content_strategies",
            "research_records", "scripts", "media_assets", "video_projects",
            "render_jobs", "approvals", "uploads", "schedules", "audit_log",
            "email_tokens", "login_challenges", "recovery_codes", "oauth_states",
            "rate_limit_events", "youtube_connect_states",
            "youtube_pending_selections", "channel_snapshots", "channel_videos", "assistant_conversations", "assistant_messages",
            "project_reviews", "upload_jobs",
        }
        self.assertTrue(expected.issubset(tables), expected - tables)

    def test_fresh_database_has_no_users_and_eight_inactive_studios(self):
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 0)
        studios = self.rows("SELECT * FROM studios ORDER BY sort_order")
        self.assertEqual(len(studios), 8)
        self.assertTrue(all(studio["is_active"] == 0 for studio in studios))

    def test_foreign_keys_are_enforced(self):
        connection = self.db()
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO sessions (id, user_id, token_hash, created_at, last_seen_at, expires_at) VALUES ('s1','missing','h','now','now','later')"
                )
            connection.rollback()
        finally:
            connection.close()

    def test_upload_privacy_is_private_at_database_level(self):
        self.register()
        uid = self.user_id()
        connection = self.db()
        try:
            connection.execute(
                """INSERT INTO channels (id, user_id, external_id, title, connected_at)
                   VALUES ('ch1', ?, 'ext1', 'Test Channel', '2026-01-01T00:00:00+00:00')""",
                (uid,),
            )
            connection.commit()
            connection.execute(
                """INSERT INTO video_projects (id, user_id, channel_id, title, format, status, created_at, updated_at)
                   VALUES ('v1', ?, 'ch1', 'A video', 'short_9x16', 'rendered', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')""",
                (uid,),
            )
            connection.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """INSERT INTO uploads (id, user_id, channel_id, video_project_id, status, privacy_status, created_at)
                       VALUES ('u1', ?, 'ch1', 'v1', 'queued', 'public', '2026-01-01T00:00:00+00:00')""",
                    (uid,),
                )
            connection.rollback()
            connection.execute(
                """INSERT INTO uploads (id, user_id, channel_id, video_project_id, status, privacy_status, created_at)
                   VALUES ('u2', ?, 'ch1', 'v1', 'queued', 'private', '2026-01-01T00:00:00+00:00')""",
                (uid,),
            )
            connection.commit()
            self.assertEqual(self.row("SELECT privacy_status FROM uploads WHERE id='u2'")["privacy_status"], "private")
        finally:
            connection.close()

    def test_composite_key_blocks_cross_user_child_rows(self):
        self.register(email="owner-a@example.com", client=self.client)
        other = self.app.test_client()
        self.register(email="owner-b@example.com", client=other)
        uid_a = self.user_id("owner-a@example.com")
        uid_b = self.user_id("owner-b@example.com")
        connection = self.db()
        try:
            connection.execute(
                """INSERT INTO channels (id, user_id, external_id, title, connected_at)
                   VALUES ('ch-a', ?, 'ext-a', 'Channel A', '2026-01-01T00:00:00+00:00')""",
                (uid_a,),
            )
            connection.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """INSERT INTO video_projects (id, user_id, channel_id, title, format, status, created_at, updated_at)
                       VALUES ('v-b', ?, 'ch-a', 'Cross owner', 'short_9x16', 'draft', 'now', 'now')""",
                    (uid_b,),
                )
            connection.rollback()
        finally:
            connection.close()

    def test_init_is_idempotent(self):
        from nova.db import init_db

        info = init_db(self.app.config["DB_PATH"], self.tmp)
        self.assertEqual(info["version"], 7)
        self.assertEqual(self.row("PRAGMA user_version")[0], 7)


if __name__ == "__main__":
    unittest.main()
