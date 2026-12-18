"""Data export and permanent deletion tests."""

from __future__ import annotations

import json
import unittest

from tests.common import DEFAULT_PASSWORD, NovaTestCase


class ExportTests(NovaTestCase):
    def test_export_contains_own_data_but_no_secrets(self):
        self.register()
        uid = self.user_id()
        connection = self.db()
        try:
            connection.execute(
                """INSERT INTO channels (id, user_id, external_id, title, connected_at)
                   VALUES ('ch-export', ?, 'ext-export', 'Export Channel', '2026-01-01T00:00:00+00:00')""",
                (uid,),
            )
            connection.commit()
        finally:
            connection.close()

        token = self.csrf("/app/security")
        response = self.client.post("/app/security/export", data={"csrf_token": token})
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertIn("nova-account-", response.headers["Content-Disposition"])
        raw = response.get_data(as_text=True)
        self.assertNotIn("password_hash", raw)
        self.assertNotIn("token_hash", raw)
        self.assertNotIn("access_token_encrypted", raw)
        self.assertNotIn("refresh_token_encrypted", raw)
        self.assertNotIn(DEFAULT_PASSWORD, raw)

        payload = json.loads(raw)
        self.assertEqual(payload["account"]["email"], "creator@example.com")
        self.assertEqual(payload["sessions"][0]["user_agent"][:1], "W")
        self.assertEqual(payload["data"]["channels"][0]["title"], "Export Channel")
        self.assertIn("audit_log", payload["data"])

    def test_export_requires_csrf(self):
        self.register()
        response = self.client.post("/app/security/export")
        self.assertEqual(response.status_code, 403)


class DeletionTests(NovaTestCase):
    def test_wrong_confirmation_or_password_does_not_delete(self):
        self.register()
        token = self.csrf("/app/security")
        response = self.client.post(
            "/app/security/delete",
            data={
                "csrf_token": token,
                "password": DEFAULT_PASSWORD,
                "confirmation": "delete",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 1)

        token = self.csrf("/app/security")
        response = self.client.post(
            "/app/security/delete",
            data={
                "csrf_token": token,
                "password": "WrongPassword123",
                "confirmation": "DELETE MY ACCOUNT",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 1)
        self.assertEqual(
            self.row("SELECT COUNT(*) AS c FROM audit_log WHERE event='account.delete_failed'")["c"],
            1,
        )

    def test_deletion_cascades_every_user_owned_row_and_clears_cookie(self):
        self.register()
        uid = self.user_id()
        connection = self.db()
        try:
            connection.execute(
                """INSERT INTO channels (id, user_id, external_id, title, connected_at)
                   VALUES ('ch-del', ?, 'ext-del', 'Delete Channel', '2026-01-01T00:00:00+00:00')""",
                (uid,),
            )
            connection.execute(
                """INSERT INTO video_projects (id, user_id, channel_id, title, format, status, created_at, updated_at)
                   VALUES ('vid-del', ?, 'ch-del', 'Delete Video', 'short_9x16', 'draft', 'now', 'now')""",
                (uid,),
            )
            connection.execute(
                """INSERT INTO uploads (id, user_id, channel_id, video_project_id, status, privacy_status, created_at)
                   VALUES ('up-del', ?, 'ch-del', 'vid-del', 'queued', 'private', 'now')""",
                (uid,),
            )
            connection.commit()
        finally:
            connection.close()

        token = self.csrf("/app/security")
        response = self.client.post(
            "/app/security/delete",
            data={
                "csrf_token": token,
                "password": DEFAULT_PASSWORD,
                "confirmation": "DELETE MY ACCOUNT",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/"))
        self.assertIsNone(self.client.get_cookie("nova_session"))
        for table in (
            "users", "sessions", "profiles", "user_settings", "channels",
            "video_projects", "uploads", "audit_log",
        ):
            self.assertEqual(
                self.row(f"SELECT COUNT(*) AS c FROM {table}")["c"],
                0,
                f"{table} still has rows after account deletion",
            )
        self.assertEqual(self.client.get("/app/overview").status_code, 302)


if __name__ == "__main__":
    unittest.main()
