"""Horizontal privilege escalation and multi-tenant isolation tests."""

from __future__ import annotations

import json
import unittest

from tests.common import NovaTestCase


class IsolationTests(NovaTestCase):
    def setUp(self):
        super().setUp()
        self.register(email="owner-a@example.com", display_name="Owner A")
        self.uid_a = self.user_id("owner-a@example.com")
        self.sid_a = self.session_id("owner-a@example.com")
        connection = self.db()
        try:
            connection.execute(
                """INSERT INTO channels (id, user_id, external_id, title, handle, connected_at)
                   VALUES ('ch-a', ?, 'ext-a', 'Owner A Private Channel', '@owner-a', '2026-01-01T00:00:00+00:00')""",
                (self.uid_a,),
            )
            connection.execute(
                """INSERT INTO video_projects (id, user_id, channel_id, title, format, status, created_at, updated_at)
                   VALUES ('vid-a', ?, 'ch-a', 'Owner A Draft', 'short_9x16', 'draft', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')""",
                (self.uid_a,),
            )
            connection.commit()
        finally:
            connection.close()

        self.client_b = self.app.test_client()
        self.register(
            email="owner-b@example.com", display_name="Owner B", client=self.client_b
        )
        self.uid_b = self.user_id("owner-b@example.com")

    def test_dashboard_queries_are_scoped_per_user(self):
        from nova import services

        with self.app.app_context():
            summary_a = services.dashboard_summary(self.uid_a)
            summary_b = services.dashboard_summary(self.uid_b)
        self.assertEqual(summary_a["counts"]["channels"], 1)
        self.assertEqual(summary_a["counts"]["videos"], 1)
        self.assertEqual(summary_b["counts"]["channels"], 0)
        self.assertEqual(summary_b["counts"]["videos"], 0)
        self.assertEqual(len(summary_b["channels"]), 0)

    def test_other_user_dashboard_and_export_do_not_leak_rows(self):
        response = self.client_b.get("/app/overview")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Owner A Private Channel", html)
        self.assertNotIn("Owner A Draft", html)
        self.assertIn("Owner B", html)

        token = self.csrf("/app/security", client=self.client_b)
        exported = self.client_b.post("/app/security/export", data={"csrf_token": token})
        self.assertEqual(exported.status_code, 200)
        self.assertNotIn("Owner A Private Channel", exported.get_data(as_text=True))
        payload = json.loads(exported.get_data(as_text=True))
        self.assertEqual(payload["account"]["email"], "owner-b@example.com")
        self.assertEqual(payload["data"]["channels"], [])

    def test_owner_export_contains_own_rows_only(self):
        token = self.csrf("/app/security", client=self.client)
        exported = self.client.post("/app/security/export", data={"csrf_token": token})
        payload = json.loads(exported.get_data(as_text=True))
        self.assertEqual(payload["account"]["email"], "owner-a@example.com")
        titles = [row["title"] for row in payload["data"]["channels"]]
        self.assertEqual(titles, ["Owner A Private Channel"])
        self.assertEqual(len(payload["data"]["video_projects"]), 1)

    def test_cannot_revoke_another_users_session(self):
        token = self.csrf("/app/security", client=self.client_b)
        response = self.client_b.post(
            f"/app/security/sessions/{self.sid_a}/revoke",
            data={"csrf_token": token},
        )
        self.assertEqual(response.status_code, 404)
        self.assertIsNone(self.row("SELECT revoked_at FROM sessions WHERE id = ?", (self.sid_a,))["revoked_at"])
        self.assertEqual(self.client.get("/app/overview").status_code, 200)

    def test_cannot_see_another_users_audit_log(self):
        connection = self.db()
        try:
            connection.execute(
                "INSERT INTO audit_log (user_id, event, detail, created_at) VALUES (?, 'secret.event', 'Owner A secret detail', '2026-01-01T00:00:00+00:00')",
                (self.uid_a,),
            )
            connection.commit()
        finally:
            connection.close()
        response = self.client_b.get("/app/security")
        html = response.get_data(as_text=True)
        self.assertNotIn("Owner A secret detail", html)
        self.assertIn("Owner B", html)


if __name__ == "__main__":
    unittest.main()
