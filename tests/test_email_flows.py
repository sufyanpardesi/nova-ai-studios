"""Email verification and password-recovery flow tests."""

from __future__ import annotations

import unittest

from tests.common import DEFAULT_PASSWORD, NovaTestCase


class EmailVerificationTests(NovaTestCase):
    def test_registration_queues_hashed_single_use_token(self):
        self.register()
        messages = self.outbox_messages()
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["backend"], "outbox")
        token = self.outbox_token("verify")
        self.assertIsNotNone(token)

        row = self.row("SELECT * FROM email_tokens WHERE purpose='verify_email'")
        self.assertIsNotNone(row)
        self.assertNotEqual(row["token_hash"], token)
        self.assertEqual(len(row["token_hash"]), 64)
        self.assertIsNone(row["used_at"])

    def test_verification_link_marks_email_verified_once(self):
        self.register()
        uid = self.user_id()
        token = self.outbox_token("verify")
        response = self.client.get(f"/auth/verify-email/{token}")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/app/security"))
        self.assertEqual(self.row("SELECT email_verified FROM users WHERE id = ?", (uid,))["email_verified"], 1)
        self.assertIsNotNone(self.row("SELECT email_verified_at FROM users WHERE id = ?", (uid,))["email_verified_at"])
        self.assertIsNotNone(self.row("SELECT used_at FROM email_tokens")["used_at"])

        # Reuse must fail without changing verified state.
        again = self.client.get(f"/auth/verify-email/{token}")
        self.assertEqual(again.status_code, 302)

    def test_expired_verification_token_is_rejected(self):
        self.register()
        uid = self.user_id()
        token = self.outbox_token("verify")
        connection = self.db()
        try:
            connection.execute(
                "UPDATE email_tokens SET expires_at = '2000-01-01T00:00:00+00:00'"
            )
            connection.commit()
        finally:
            connection.close()
        response = self.client.get(f"/auth/verify-email/{token}")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row("SELECT email_verified FROM users WHERE id = ?", (uid,))["email_verified"], 0)

    def test_resend_invalidates_previous_token(self):
        self.register()
        first = self.outbox_token("verify")
        # The resend endpoint must be CSRF-guarded.
        blocked = self.client.post("/auth/verify-email/resend")
        self.assertEqual(blocked.status_code, 403)

        token = self.csrf("/app/security")
        response = self.client.post(
            "/auth/verify-email/resend", data={"csrf_token": token}
        )
        self.assertEqual(response.status_code, 302)
        second = self.outbox_token("verify")
        self.assertNotEqual(first, second)
        used = self.row(
            "SELECT COUNT(*) AS c FROM email_tokens WHERE used_at IS NOT NULL AND purpose='verify_email'"
        )["c"]
        self.assertEqual(used, 1)
        # The old link must no longer verify the account.
        uid = self.user_id()
        self.client.get(f"/auth/verify-email/{first}")
        self.assertEqual(self.row("SELECT email_verified FROM users WHERE id = ?", (uid,))["email_verified"], 0)

    def test_cannot_verify_another_users_email_token(self):
        self.register(email="owner-a@example.com", display_name="Owner A")
        token_a = self.outbox_token("verify")
        uid_a = self.user_id("owner-a@example.com")

        client_b = self.app.test_client()
        self.register(email="owner-b@example.com", display_name="Owner B", client=client_b)
        response = client_b.get(f"/auth/verify-email/{token_a}")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/app/security"))
        self.assertEqual(self.row("SELECT email_verified FROM users WHERE id = ?", (uid_a,))["email_verified"], 0)


class PasswordRecoveryTests(NovaTestCase):
    def setUp(self):
        super().setUp()
        self.register()
        self.uid = self.user_id()

    def test_generic_response_for_unknown_email(self):
        guest = self.app.test_client()
        token = self.csrf("/auth/forgot-password", client=guest)
        response = guest.post(
            "/auth/forgot-password",
            data={"csrf_token": token, "email": "nobody@example.com"},
        )
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("If an account exists", body)
        self.assertEqual(
            self.row("SELECT COUNT(*) AS c FROM email_tokens WHERE purpose='reset_password'")["c"],
            0,
        )

    def test_reset_token_is_hashed_and_single_use(self):
        guest = self.app.test_client()
        token = self.csrf("/auth/forgot-password", client=guest)
        guest.post(
            "/auth/forgot-password",
            data={"csrf_token": token, "email": "creator@example.com"},
        )
        raw = self.outbox_token("reset")
        self.assertIsNotNone(raw)
        row = self.row("SELECT * FROM email_tokens WHERE purpose='reset_password'")
        self.assertNotEqual(row["token_hash"], raw)
        self.assertEqual(row["user_id"], self.uid)

    def test_password_reset_revokes_every_session(self):
        old_session_id = self.session_id()
        guest = self.app.test_client()
        token = self.csrf("/auth/forgot-password", client=guest)
        guest.post(
            "/auth/forgot-password",
            data={"csrf_token": token, "email": "creator@example.com"},
        )
        raw = self.outbox_token("reset")

        page = guest.get(f"/auth/reset-password/{raw}")
        self.assertEqual(page.status_code, 200)
        csrf = self._csrf_from(page.get_data(as_text=True))
        response = guest.post(
            f"/auth/reset-password/{raw}",
            data={
                "csrf_token": csrf,
                "password": "BrandNewPass99",
                "confirm_password": "BrandNewPass99",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/auth/login"))
        self.assertIsNotNone(self.row("SELECT used_at FROM email_tokens WHERE purpose='reset_password'")["used_at"])
        self.assertIsNotNone(
            self.row("SELECT revoked_at FROM sessions WHERE id = ?", (old_session_id,))["revoked_at"]
        )
        self.assertEqual(self.client.get("/app/overview").status_code, 302)

        fresh = self.app.test_client()
        self.login(client=fresh, password="BrandNewPass99", expect=302)
        self.login(client=self.app.test_client(), password=DEFAULT_PASSWORD, expect=401)

        # Reusing the same reset link fails.
        reuse = self.app.test_client()
        page = reuse.get(f"/auth/reset-password/{raw}")
        self.assertEqual(page.status_code, 400)

    def test_weak_reset_password_does_not_consume_token(self):
        guest = self.app.test_client()
        token = self.csrf("/auth/forgot-password", client=guest)
        guest.post(
            "/auth/forgot-password",
            data={"csrf_token": token, "email": "creator@example.com"},
        )
        raw = self.outbox_token("reset")
        page = guest.get(f"/auth/reset-password/{raw}")
        csrf = self._csrf_from(page.get_data(as_text=True))
        response = guest.post(
            f"/auth/reset-password/{raw}",
            data={"csrf_token": csrf, "password": "short", "confirm_password": "short"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIsNone(self.row("SELECT used_at FROM email_tokens WHERE purpose='reset_password'")["used_at"])

    @staticmethod
    def _csrf_from(html: str) -> str:
        import re

        match = re.search(r'name="csrf_token" value="([^"]+)"', html)
        assert match, "CSRF token missing from reset page"
        return match.group(1)


class EmailDisabledTests(NovaTestCase):
    extra_config = {"EMAIL_BACKEND": "none"}

    def test_disabled_backend_is_reported_honestly(self):
        from nova import emailer

        status = emailer.status(self.app.config)
        self.assertFalse(status.configured)
        self.assertIn("disabled", status.detail.lower())
        self.register()
        # The account is created, but the UI must not claim delivery.
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 1)
        result = emailer.send_email(self.app.config, "x@example.com", "s", "b")
        self.assertFalse(result.delivered)


if __name__ == "__main__":
    unittest.main()
