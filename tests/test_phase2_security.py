"""Phase 2 cross-cutting security: rotation, rate limiting, CSRF, IDOR, deletion."""

from __future__ import annotations

import unittest

from tests.common import BASE_RATE_LIMITS, DEFAULT_PASSWORD, NovaTestCase


class SessionRotationTests(NovaTestCase):
    def test_password_change_rotates_current_session_cookie(self):
        self.register()
        old_value = self.client.get_cookie("nova_session").value
        old_sid = self.session_id()
        token = self.csrf("/app/security")
        response = self.client.post(
            "/app/security/password",
            data={
                "csrf_token": token,
                "current_password": DEFAULT_PASSWORD,
                "new_password": "RotatedPass123",
                "confirm_password": "RotatedPass123",
            },
        )
        self.assertEqual(response.status_code, 302)
        new_value = self.client.get_cookie("nova_session").value
        self.assertNotEqual(old_value, new_value)
        self.assertIsNotNone(
            self.row("SELECT revoked_at FROM sessions WHERE id = ?", (old_sid,))["revoked_at"]
        )
        active = self.row("SELECT id FROM sessions WHERE revoked_at IS NULL")
        self.assertNotEqual(active["id"], old_sid)
        self.assertEqual(self.client.get("/app/overview").status_code, 200)


class DatabaseRateLimitTests(NovaTestCase):
    rate_limits = {
        **BASE_RATE_LIMITS,
        "login": {"limit": 2, "window": 900},
        "reset": {"limit": 1, "window": 900},
    }

    def test_limiter_is_database_backed_and_persists_events(self):
        limiter = self.app.extensions["nova_limiter"]
        self.assertEqual(limiter.backend_name, "database")
        self.register()
        guest = self.app.test_client()
        for _ in range(2):
            token = self.csrf("/auth/login", client=guest)
            response = guest.post(
                "/auth/login",
                data={
                    "csrf_token": token,
                    "email": "creator@example.com",
                    "password": "WrongPassword123",
                },
            )
            self.assertEqual(response.status_code, 401)
        self.assertGreater(
            self.row("SELECT COUNT(*) AS c FROM rate_limit_events")["c"], 0
        )

    def test_forgot_password_is_rate_limited(self):
        self.register()
        guest = self.app.test_client()
        for _ in range(1):
            token = self.csrf("/auth/forgot-password", client=guest)
            response = guest.post(
                "/auth/forgot-password",
                data={"csrf_token": token, "email": "creator@example.com"},
            )
            self.assertEqual(response.status_code, 200)
        token = self.csrf("/auth/forgot-password", client=guest)
        blocked = guest.post(
            "/auth/forgot-password",
            data={"csrf_token": token, "email": "creator@example.com"},
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)


class NewEndpointCsrfTests(NovaTestCase):
    def setUp(self):
        super().setUp()
        self.register()

    def test_state_changing_phase_two_endpoints_require_csrf(self):
        for path in (
            "/auth/verify-email/resend",
            "/app/security/2fa/setup",
            "/app/security/2fa/enable",
            "/app/security/2fa/disable",
            "/app/security/2fa/recovery-codes",
            "/app/security/google/disconnect",
            "/auth/2fa/cancel",
        ):
            response = self.client.post(path, data={})
            self.assertEqual(response.status_code, 403, path)

    def test_unauthenticated_forgot_password_post_still_needs_csrf(self):
        guest = self.app.test_client()
        response = guest.post(
            "/auth/forgot-password", data={"email": "someone@example.com"}
        )
        self.assertEqual(response.status_code, 403)


class NewPageHardeningTests(NovaTestCase):
    def test_new_auth_pages_render_with_strict_headers(self):
        for path in ("/auth/forgot-password", "/auth/login", "/auth/register"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            headers = response.headers
            self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
            self.assertNotIn("unsafe-inline", headers["Content-Security-Policy"])
            self.assertIn("no-store", headers["Cache-Control"])
            self.assertNotIn(' style="', response.get_data(as_text=True))


class AuthDataDeletionTests(NovaTestCase):
    def test_deletion_cascades_phase_two_auth_rows(self):
        self.register()
        uid = self.user_id()
        connection = self.db()
        try:
            connection.execute(
                """INSERT INTO email_tokens (id, user_id, purpose, token_hash, created_at, expires_at)
                   VALUES ('tok_x', ?, 'verify_email', 'hash_x', 'now', 'later')""",
                (uid,),
            )
            connection.execute(
                """INSERT INTO login_challenges (id, user_id, token_hash, created_at, expires_at)
                   VALUES ('chl_x', ?, 'hash_y', 'now', 'later')""",
                (uid,),
            )
            connection.execute(
                """INSERT INTO recovery_codes (id, user_id, code_hash, created_at)
                   VALUES ('rc_x', ?, 'hash_z', 'now')""",
                (uid,),
            )
            connection.execute(
                """INSERT INTO oauth_connections
                   (id, user_id, provider, provider_account_id, created_at, updated_at)
                   VALUES ('oa_x', ?, 'google', 'sub-x', 'now', 'now')""",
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
        for table in (
            "users",
            "email_tokens",
            "login_challenges",
            "recovery_codes",
            "oauth_connections",
        ):
            self.assertEqual(
                self.row(f"SELECT COUNT(*) AS c FROM {table}")["c"],
                0,
                f"{table} still has rows after deletion",
            )


if __name__ == "__main__":
    unittest.main()
