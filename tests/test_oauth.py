"""Google OAuth 2.0 / OIDC flow tests using a mocked transport.

These tests exercise the real authorization-code + PKCE + state + nonce logic
and the real RS256 signature verifier. They inject a fake token endpoint and a
fixed JWKS, so they prove correctness of the implementation, not that a live
Google project is configured.
"""

from __future__ import annotations

import base64
import json
import time
import unittest

from nova import auth, google_oauth
from tests import oauth_helpers
from tests.common import NovaTestCase

CLIENT_ID = "test-client.apps.googleusercontent.com"

OAUTH_CONFIG = {
    "GOOGLE_CLIENT_ID": CLIENT_ID,
    "GOOGLE_CLIENT_SECRET": "test-secret-never-real",
    "GOOGLE_REDIRECT_URI": "http://localhost:4000/auth/google/callback",
    "GOOGLE_OAUTH_ENABLED": True,
    "GOOGLE_JWKS": oauth_helpers.jwks(),
}


class _OAuthBase(NovaTestCase):
    extra_config = OAUTH_CONFIG

    def setUp(self):
        super().setUp()
        self.id_token = ""
        self.token_calls = []

        def fake_post(url, data):
            self.token_calls.append((url, dict(data)))
            return {"id_token": self.id_token, "access_token": "fake-access"}

        self.app.config["GOOGLE_HTTP_POST"] = fake_post

    def make_state(self, mode="login", user_id=None, next_path=""):
        with self.app.app_context():
            return auth.create_oauth_state(mode, user_id, next_path)

    def token_for(self, nonce, **overrides):
        payload = oauth_helpers.claims(CLIENT_ID, nonce, **overrides)
        return oauth_helpers.sign_id_token(payload)

    def callback(self, state, code="auth-code"):
        return self.client.get(f"/auth/google/callback?code={code}&state={state}")


class OAuthMockTests(_OAuthBase):
    def test_authorization_code_login_creates_isolated_account(self):
        state, nonce, verifier = self.make_state()
        self.id_token = self.token_for(nonce)
        response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/app/overview"))
        self.assertIsNotNone(self.client.get_cookie("nova_session"))

        user = self.row("SELECT * FROM users")
        self.assertEqual(user["email"], "google.user@example.com")
        self.assertEqual(user["email_verified"], 1)
        self.assertEqual(user["password_auth_enabled"], 0)
        connection = self.row("SELECT * FROM oauth_connections")
        self.assertEqual(connection["provider"], "google")
        self.assertEqual(connection["provider_account_id"], "google-subject-1")
        self.assertIsNone(connection["access_token_encrypted"])
        self.assertIsNone(connection["refresh_token_encrypted"])
        session = self.row("SELECT * FROM sessions")
        self.assertEqual(session["auth_method"], "google")
        _, sent = self.token_calls[0]
        self.assertEqual(sent["code_verifier"], verifier)
        self.assertNotIn("youtube", str(sent).lower())

    def test_tampered_signature_is_rejected(self):
        state, nonce, _ = self.make_state()
        token = self.token_for(nonce)
        header, payload, _signature = token.split(".")
        self.id_token = f"{header}.{payload}.{'A' * 342}"
        response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/auth/login"))
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 0)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM oauth_connections")["c"], 0)

    def test_wrong_nonce_is_rejected(self):
        state, _nonce, _ = self.make_state()
        self.id_token = self.token_for("a-different-nonce")
        response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 0)
        self.assertEqual(
            self.row("SELECT COUNT(*) AS c FROM audit_log WHERE event='oauth.failed'")["c"], 1
        )

    def test_wrong_audience_is_rejected(self):
        state, nonce, _ = self.make_state()
        self.id_token = self.token_for(nonce, audience="another-client")
        response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 0)

    def test_wrong_issuer_is_rejected(self):
        state, nonce, _ = self.make_state()
        self.id_token = self.token_for(nonce, issuer="https://evil.example")
        response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 0)

    def test_expired_token_is_rejected(self):
        state, nonce, _ = self.make_state()
        self.id_token = self.token_for(nonce, now=time.time() - 3600, ttl=60)
        response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 0)

    def test_unverified_google_email_is_rejected(self):
        state, nonce, _ = self.make_state()
        self.id_token = self.token_for(nonce, email_verified=False)
        response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 0)

    def test_unsupported_algorithm_is_rejected(self):
        state, nonce, _ = self.make_state()
        payload = oauth_helpers.claims(CLIENT_ID, nonce)
        header = (
            base64.urlsafe_b64encode(
                json.dumps({"alg": "HS256", "kid": oauth_helpers.KEY_ID}).encode()
            )
            .decode()
            .rstrip("=")
        )
        body = (
            base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        )
        self.id_token = f"{header}.{body}.{'A' * 342}"
        response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 0)

    def test_state_is_single_use(self):
        state, nonce, _ = self.make_state()
        self.id_token = self.token_for(nonce)
        first = self.callback(state)
        self.assertEqual(first.status_code, 302)
        self.id_token = self.token_for(nonce, subject="other-subject")
        second = self.callback(state)
        self.assertEqual(second.status_code, 400)
        self.assertIn("expired", second.get_data(as_text=True))
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 1)

    def test_expired_state_is_rejected(self):
        state, nonce, _ = self.make_state()
        connection = self.db()
        try:
            connection.execute(
                "UPDATE oauth_states SET expires_at = ? WHERE state_hash = ?",
                ("2000-01-01T00:00:00+00:00", auth.token_digest(state)),
            )
            connection.commit()
        finally:
            connection.close()
        self.id_token = self.token_for(nonce)
        response = self.callback(state)
        self.assertEqual(response.status_code, 400)

    def test_missing_state_is_rejected(self):
        response = self.client.get("/auth/google/callback?code=abc")
        self.assertEqual(response.status_code, 400)

    def test_google_denied_returns_safe_message(self):
        response = self.client.get("/auth/google/callback?error=access_denied")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/auth/login"))


class OAuthAccountLinkingTests(_OAuthBase):
    def test_verified_existing_account_links_and_signs_in(self):
        self.register(email="google.user@example.com")
        self.assertEqual(self.row("SELECT email_verified FROM users")["email_verified"], 0)
        connection = self.db()
        try:
            connection.execute("UPDATE users SET email_verified = 1")
            connection.commit()
        finally:
            connection.close()

        state, nonce, _ = self.make_state()
        self.id_token = self.token_for(nonce)
        response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM users")["c"], 1)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM oauth_connections")["c"], 1)

    def test_unverified_local_account_requires_password_before_linking(self):
        self.register(email="google.user@example.com")
        state, nonce, _ = self.make_state()
        self.id_token = self.token_for(nonce)
        response = self.callback(state)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/auth/login"))
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM oauth_connections")["c"], 0)
        self.assertEqual(
            self.row(
                "SELECT COUNT(*) AS c FROM audit_log WHERE event='oauth.link_requires_password'"
            )["c"],
            1,
        )

    def test_link_mode_links_signed_in_account_with_matching_email(self):
        self.register(email="creator@example.com")
        uid = self.user_id()
        state, nonce, _ = self.make_state(
            mode="link", user_id=uid, next_path="/app/security"
        )
        self.id_token = self.token_for(nonce, email="creator@example.com")
        response = self.client.get(f"/auth/google/callback?code=c&state={state}")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/app/security"))
        self.assertEqual(
            self.row(
                "SELECT COUNT(*) AS c FROM oauth_connections WHERE user_id = ?", (uid,)
            )["c"],
            1,
        )

    def test_link_mode_rejects_mismatched_email(self):
        self.register(email="creator@example.com")
        uid = self.user_id()
        state, nonce, _ = self.make_state(mode="link", user_id=uid)
        self.id_token = self.token_for(nonce, email="different@example.com")
        response = self.client.get(f"/auth/google/callback?code=c&state={state}")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/app/security"))
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM oauth_connections")["c"], 0)


class OAuthDisabledTests(NovaTestCase):
    def test_disabled_flow_never_contacts_google(self):
        called = []
        self.app.config["GOOGLE_HTTP_POST"] = lambda *a: called.append(a)
        response = self.client.get("/auth/google")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(called, [])
        status = google_oauth.status(self.app.config)
        self.assertFalse(status.enabled)
        self.assertFalse(status.configured)


if __name__ == "__main__":
    unittest.main()
