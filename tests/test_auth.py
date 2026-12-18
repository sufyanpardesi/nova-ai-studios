"""Authentication, session and CSRF tests."""

from __future__ import annotations

import hashlib
import unittest
from datetime import datetime, timedelta, timezone

from tests.common import BASE_RATE_LIMITS, DEFAULT_PASSWORD, NovaTestCase


class RegistrationTests(NovaTestCase):
    def test_register_creates_isolated_account_records(self):
        response = self.register(display_name="Ayesha Khan", email="Ayesha@Example.COM")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/app/overview"))

        user = self.row("SELECT * FROM users")
        self.assertEqual(user["email"], "ayesha@example.com")
        self.assertTrue(user["password_hash"].startswith("scrypt$"))
        self.assertNotIn(DEFAULT_PASSWORD, user["password_hash"])
        self.assertEqual(user["email_verified"], 0)

        profile = self.row("SELECT * FROM profiles")
        self.assertEqual(profile["display_name"], "Ayesha Khan")
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM user_settings")["c"], 1)

        events = [row["event"] for row in self.rows("SELECT event FROM audit_log ORDER BY id")]
        self.assertIn("account.created", events)
        self.assertIn("account.signup_completed", events)

    def test_registration_sets_hardened_session_cookie(self):
        response = self.register()
        raw = "; ".join(response.headers.getlist("Set-Cookie"))
        self.assertIn("nova_session=", raw)
        self.assertIn("HttpOnly", raw)
        self.assertIn("SameSite=Lax", raw)
        self.assertIn("Path=/", raw)
        self.assertNotIn("Secure", raw.split("nova_session=")[1].split(";")[0])

    def test_session_token_is_stored_hashed(self):
        self.register()
        cookie = self.client.get_cookie("nova_session")
        self.assertIsNotNone(cookie)
        stored = self.row("SELECT token_hash FROM sessions")["token_hash"]
        self.assertNotEqual(stored, cookie.value)
        self.assertEqual(stored, hashlib.sha256(cookie.value.encode()).hexdigest())

    def test_duplicate_email_is_rejected(self):
        self.register(email="duplicate@example.com")
        other = self.app.test_client()
        token = self.csrf("/auth/register", client=other)
        response = other.post(
            "/auth/register",
            data={
                "csrf_token": token,
                "display_name": "Second Account",
                "email": "DUPLICATE@example.com",
                "password": DEFAULT_PASSWORD,
                "confirm_password": DEFAULT_PASSWORD,
                "accept_terms": "yes",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("already exists", response.get_data(as_text=True))
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 1)

    def test_weak_or_mismatched_password_is_rejected(self):
        other = self.app.test_client()
        token = self.csrf("/auth/register", client=other)
        response = other.post(
            "/auth/register",
            data={
                "csrf_token": token,
                "display_name": "Weak User",
                "email": "weak@example.com",
                "password": "short",
                "confirm_password": "different",
                "accept_terms": "yes",
            },
        )
        self.assertEqual(response.status_code, 400)
        body = response.get_data(as_text=True)
        self.assertIn("at least 10 characters", body)
        self.assertIn("do not match", body)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 0)

    def test_terms_are_required(self):
        other = self.app.test_client()
        token = self.csrf("/auth/register", client=other)
        response = other.post(
            "/auth/register",
            data={
                "csrf_token": token,
                "display_name": "No Terms",
                "email": "noterms@example.com",
                "password": DEFAULT_PASSWORD,
                "confirm_password": DEFAULT_PASSWORD,
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("accept", response.get_data(as_text=True).lower())
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 0)

    def test_display_name_xss_is_escaped_in_dashboard(self):
        payload = "<img src=x onerror=alert(1)>"
        self.register(display_name=payload)
        response = self.client.get("/app/overview")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(payload, html)
        self.assertIn("&lt;img", html)


class LoginTests(NovaTestCase):
    def test_login_and_logout_lifecycle(self):
        self.register()
        other = self.app.test_client()
        response = self.login(client=other)
        self.assertEqual(response.status_code, 302)
        self.assertIsNotNone(other.get_cookie("nova_session"))
        self.assertEqual(
            self.row("SELECT COUNT(*) AS c FROM audit_log WHERE event='login.success'")["c"], 1
        )

        token = self.csrf("/app/security", client=other)
        response = other.post("/auth/logout", data={"csrf_token": token})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.row(
                "SELECT COUNT(*) AS c FROM sessions s JOIN users u ON u.id=s.user_id "
                "WHERE u.email='creator@example.com' AND s.revoked_at IS NULL"
            )["c"],
            1,
        )
        self.assertEqual(other.get("/app/overview").status_code, 302)

    def test_wrong_password_and_unknown_email_share_generic_message(self):
        self.register()
        client_a = self.app.test_client()
        token = self.csrf("/auth/login", client=client_a)
        wrong = client_a.post(
            "/auth/login",
            data={"csrf_token": token, "email": "creator@example.com", "password": "WrongPassword123"},
        )
        client_b = self.app.test_client()
        token = self.csrf("/auth/login", client=client_b)
        unknown = client_b.post(
            "/auth/login",
            data={"csrf_token": token, "email": "nobody@example.com", "password": "WrongPassword123"},
        )
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(unknown.status_code, 401)
        self.assertIn("Email or password is incorrect.", wrong.get_data(as_text=True))
        self.assertIn("Email or password is incorrect.", unknown.get_data(as_text=True))
        self.assertEqual(
            self.row("SELECT COUNT(*) AS c FROM audit_log WHERE event='login.failed'")["c"], 2
        )

    def test_login_rejects_external_redirect(self):
        self.register()
        other = self.app.test_client()
        response = self.login(client=other, next_target="//evil.example/phish")
        location = response.headers["Location"]
        self.assertNotIn("evil.example", location)
        self.assertTrue(location.endswith("/app/overview"))

    def test_login_honours_internal_next_path(self):
        self.register()
        other = self.app.test_client()
        response = self.login(client=other, next_target="/app/security")
        self.assertTrue(response.headers["Location"].endswith("/app/security"))

    def test_guest_only_redirects_signed_in_user(self):
        self.register()
        response = self.client.get("/auth/login")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/app/overview"))


class SessionSecurityTests(NovaTestCase):
    def test_expired_session_is_revoked_and_cookie_cleared(self):
        self.register()
        past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
        connection = self.db()
        try:
            connection.execute("UPDATE sessions SET expires_at = ?", (past,))
            connection.commit()
        finally:
            connection.close()

        response = self.client.get("/app/overview")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/auth/login", response.headers["Location"])
        self.assertIsNotNone(self.row("SELECT revoked_at FROM sessions")["revoked_at"])
        self.assertIn("nova_session=;", "; ".join(response.headers.getlist("Set-Cookie")))

    def test_idle_session_is_revoked(self):
        self.register()
        stale = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat(timespec="seconds")
        connection = self.db()
        try:
            connection.execute("UPDATE sessions SET last_seen_at = ?", (stale,))
            connection.commit()
        finally:
            connection.close()
        self.assertEqual(self.client.get("/app/overview").status_code, 302)

    def test_password_change_revokes_other_devices(self):
        self.register()
        other = self.app.test_client()
        self.login(client=other)

        token = self.csrf("/app/security", client=self.client)
        response = self.client.post(
            "/app/security/password",
            data={
                "csrf_token": token,
                "current_password": DEFAULT_PASSWORD,
                "new_password": "NewCorrectHorse43",
                "confirm_password": "NewCorrectHorse43",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(other.get("/app/overview").status_code, 302)
        self.assertEqual(self.client.get("/app/overview").status_code, 200)
        active = self.row(
            "SELECT COUNT(*) AS c FROM sessions WHERE revoked_at IS NULL"
        )["c"]
        self.assertEqual(active, 1)

        third = self.app.test_client()
        self.login(client=third, password=DEFAULT_PASSWORD, expect=401)
        fresh = self.app.test_client()
        self.login(client=fresh, password="NewCorrectHorse43", expect=302)

    def test_revoking_current_session_signs_out(self):
        self.register()
        sid = self.session_id()
        token = self.csrf("/app/security")
        response = self.client.post(
            f"/app/security/sessions/{sid}/revoke", data={"csrf_token": token}
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/auth/login", response.headers["Location"])
        self.assertEqual(self.client.get("/app/overview").status_code, 302)


class SecureCookieTests(NovaTestCase):
    cookie_secure = True

    def test_secure_flag_is_set_when_configured(self):
        response = self.register()
        raw = "; ".join(response.headers.getlist("Set-Cookie"))
        self.assertIn("nova_session=", raw)
        self.assertIn("Secure", raw)


class RateLimitTests(NovaTestCase):
    rate_limits = {
        **BASE_RATE_LIMITS,
        "login": {"limit": 2, "window": 900},
        "register": {"limit": 2, "window": 900},
    }

    def test_login_rate_limit_returns_429(self):
        self.register()
        other = self.app.test_client()
        for _ in range(2):
            token = self.csrf("/auth/login", client=other)
            response = other.post(
                "/auth/login",
                data={
                    "csrf_token": token,
                    "email": "creator@example.com",
                    "password": "WrongPassword123",
                },
            )
            self.assertEqual(response.status_code, 401)
        token = self.csrf("/auth/login", client=other)
        blocked = other.post(
            "/auth/login",
            data={
                "csrf_token": token,
                "email": "creator@example.com",
                "password": "WrongPassword123",
            },
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)
        self.assertIn("Too many attempts", blocked.get_data(as_text=True))

    def test_register_rate_limit_returns_429(self):
        other = self.app.test_client()
        for index in range(2):
            token = self.csrf("/auth/register", client=other)
            response = other.post(
                "/auth/register",
                data={
                    "csrf_token": token,
                    "display_name": "Rate User",
                    "email": f"rate{index}@example.com",
                    "password": "short",
                    "confirm_password": "short",
                    "accept_terms": "yes",
                },
            )
            self.assertEqual(response.status_code, 400)
        token = self.csrf("/auth/register", client=other)
        blocked = other.post(
            "/auth/register",
            data={
                "csrf_token": token,
                "display_name": "Rate User",
                "email": "rate-final@example.com",
                "password": DEFAULT_PASSWORD,
                "confirm_password": DEFAULT_PASSWORD,
                "accept_terms": "yes",
            },
        )
        self.assertEqual(blocked.status_code, 429)


if __name__ == "__main__":
    unittest.main()
