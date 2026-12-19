"""HTTP behavior, CSRF, headers, pages and honest empty states."""

from __future__ import annotations

import json
import re
import unittest

from tests.common import NovaTestCase

APP_PATHS = [
    "/app/overview",
    "/app/channels",
    "/app/studios",
    "/app/trends",
    "/app/calendar",
    "/app/generator",
    "/app/library",
    "/app/review",
    "/app/uploads",
    "/app/history",
    "/app/analytics",
    "/app/settings",
    "/app/security",
    "/app/help",
]

MODULE_PATHS = [
    "/app/trends",
    "/app/calendar",
    "/app/generator",
    "/app/library",
    "/app/review",
    "/app/uploads",
    "/app/history",
    "/app/analytics",
]


class PublicPageTests(NovaTestCase):
    def test_landing_page_is_honest_and_self_contained(self):
        response = self.client.get("/")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("One platform. Multiple studios.", html)
        self.assertIn("Phase 9 foundation is live", html)
        self.assertIn("Google sign-in", html)
        self.assertIn("Not configured", html)
        self.assertIn("not affiliated with Google or YouTube", html)
        self.assertIn('name="viewport"', html)
        self.assertIn("Content-Security-Policy", response.headers)
        self.assertNotIn('src="http', html)
        self.assertNotIn('href="http', html)
        self.assertNotIn(' style="', html)

    def test_auth_pages_render(self):
        for path in ("/auth/login", "/auth/register"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            html = response.get_data(as_text=True)
            self.assertIn("Google", html)
            self.assertIn("Not configured", html)
            self.assertIn('name="csrf_token"', html)
            self.assertNotIn(' style="', html)

    def test_google_signin_endpoints_are_not_configured(self):
        for path in ("/auth/google", "/auth/google/callback"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 503)
            html = response.get_data(as_text=True)
            self.assertIn("Google sign-in is not enabled yet", html)
            self.assertIn("No request was sent to Google", html)

    def test_health_endpoint(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.get_data(as_text=True))
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["phase"], 9)
        self.assertEqual(payload["database"], "ok")
        self.assertNotIn("secret", response.get_data(as_text=True).lower())

    def test_robots_blocks_private_areas(self):
        response = self.client.get("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Disallow: /app", response.get_data(as_text=True))
        self.assertIn("Disallow: /auth", response.get_data(as_text=True))

    def test_unknown_page_returns_404(self):
        response = self.client.get("/this-does-not-exist")
        self.assertEqual(response.status_code, 404)
        self.assertIn("Page not found", response.get_data(as_text=True))

    def test_public_responses_have_security_headers(self):
        response = self.client.get("/")
        csp = response.headers["Content-Security-Policy"]
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertEqual(response.headers["Referrer-Policy"], "strict-origin-when-cross-origin")
        self.assertIn("Permissions-Policy", response.headers)
        self.assertEqual(response.headers["Cross-Origin-Opener-Policy"], "same-origin")
        self.assertIn("no-cache", response.headers.get("Cache-Control", ""))


class AuthenticatedPageTests(NovaTestCase):
    def setUp(self):
        super().setUp()
        self.register(display_name="Page Tester")

    def test_all_app_pages_render_without_fake_data(self):
        for path in APP_PATHS:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            html = response.get_data(as_text=True)
            self.assertNotIn(' style="', html, f"inline style on {path}")
            self.assertNotIn('src="http', html, f"external asset on {path}")
            self.assertIn("Page Tester", html)

    def test_overview_uses_real_zero_values(self):
        response = self.client.get("/app/overview")
        html = response.get_data(as_text=True)
        values = re.findall(r'stat-card__value">([^<]+)<', html)
        self.assertEqual(values, ["0", "0", "0", "0"])
        self.assertIn("No render jobs", html)
        self.assertIn("Your video library is empty", html)
        self.assertIn("No channel connected", html)
        self.assertIn("Studio overview", html)

    def test_module_pages_are_live_and_honest(self):
        # Phase 8 modules are now implemented locally (no fake data / no real publishing).
        phase8 = ["/app/calendar", "/app/review", "/app/uploads", "/app/history", "/app/analytics"]
        for path in phase8:
            response = self.client.get(path)
            html = response.get_data(as_text=True)
            self.assertEqual(response.status_code, 200, path)
            self.assertNotIn("Not active yet", html, path)
            self.assertNotIn("Why it is empty", html, path)
        for path in ["/app/trends", "/app/generator", "/app/library"]:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertNotIn("Not active yet", response.get_data(as_text=True), path)

    def test_channels_page_is_honest_and_read_only(self):
        response = self.client.get("/app/channels")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("My Channels", html)
        self.assertIn("Read-only", html)
        self.assertIn("No YouTube channel connected", html)
        self.assertNotIn("Not active yet", html)
        self.assertNotIn("access_token", html.lower().replace("no access token", ""))

    def test_studios_page_lists_catalog_and_workspace_state(self):
        response = self.client.get("/app/studios")
        html = response.get_data(as_text=True)
        self.assertIn("Choose a studio. Build a real project.", html)
        self.assertIn("Islamic Studio", html)
        self.assertIn("Cartoon &amp; Animation Studio", html)
        self.assertIn("Phase 4 (local workspace)", html)
        self.assertNotIn("Phase 4 has not started", html)

    def test_settings_and_security_pages_render_real_state(self):
        settings = self.client.get("/app/settings").get_data(as_text=True)
        self.assertIn("Account identity", settings)
        self.assertIn("Not verified", settings)
        self.assertIn("creator@example.com", settings)

        security = self.client.get("/app/security").get_data(as_text=True)
        self.assertIn("Active sessions", security)
        self.assertIn("This device", security)
        self.assertIn("Scrypt", security)
        self.assertIn("DELETE MY ACCOUNT", security)
        self.assertIn("Export JSON", security)

    def test_help_page_is_honest(self):
        html = self.client.get("/app/help").get_data(as_text=True)
        self.assertIn("Google OAuth is not configured", html)
        self.assertIn("No subscription is required", html)
        self.assertIn("recover a forgotten password", html)

    def test_app_responses_are_not_cached(self):
        response = self.client.get("/app/overview")
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_profile_can_be_updated(self):
        token = self.csrf("/app/settings")
        response = self.client.post(
            "/app/settings",
            data={
                "csrf_token": token,
                "display_name": "Updated Name",
                "bio": "Building an original channel.",
                "locale": "ur",
                "timezone": "Asia/Karachi",
            },
        )
        self.assertEqual(response.status_code, 302)
        profile = self.row("SELECT * FROM profiles")
        self.assertEqual(profile["display_name"], "Updated Name")
        self.assertEqual(profile["locale"], "ur")
        self.assertEqual(profile["timezone"], "Asia/Karachi")
        self.assertIn("Updated Name", self.client.get("/app/overview").get_data(as_text=True))

    def test_profile_validation_is_server_side(self):
        token = self.csrf("/app/settings")
        response = self.client.post(
            "/app/settings",
            data={
                "csrf_token": token,
                "display_name": "A",
                "bio": "x" * 400,
                "locale": "xx",
                "timezone": "Mars/Olympus",
            },
        )
        self.assertEqual(response.status_code, 302)
        profile = self.row("SELECT * FROM profiles")
        self.assertEqual(profile["display_name"], "Page Tester")
        self.assertEqual(profile["locale"], "en")


class CsrfTests(NovaTestCase):
    def setUp(self):
        super().setUp()
        self.register()

    def test_post_without_token_is_rejected(self):
        response = self.client.post(
            "/app/settings", data={"display_name": "No Token"}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.row("SELECT display_name FROM profiles")["display_name"], "Test Creator")

    def test_post_with_wrong_token_is_rejected(self):
        response = self.client.post(
            "/app/settings",
            data={"csrf_token": "wrong-token", "display_name": "Bad Token"},
        )
        self.assertEqual(response.status_code, 403)

    def test_cross_origin_post_is_rejected_even_with_valid_token(self):
        token = self.csrf("/app/settings")
        response = self.client.post(
            "/app/settings",
            data={"csrf_token": token, "display_name": "Cross Site"},
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.row("SELECT display_name FROM profiles")["display_name"], "Test Creator")

    def test_token_rotates_after_login(self):
        other = self.app.test_client()
        old_token = self.csrf("/auth/login", client=other)
        response = other.post(
            "/auth/login",
            data={
                "csrf_token": old_token,
                "email": "creator@example.com",
                "password": "CorrectHorse42",
            },
        )
        self.assertEqual(response.status_code, 302)
        # The pre-login token belongs to the old session and must not authorise
        # a state-changing request in the new authenticated session.
        blocked = other.post(
            "/app/settings",
            data={"csrf_token": old_token, "display_name": "Replay"},
        )
        self.assertEqual(blocked.status_code, 403)

    def test_logout_requires_post_with_token(self):
        self.assertEqual(self.client.get("/auth/logout").status_code, 405)
        response = self.client.post("/auth/logout")
        self.assertEqual(response.status_code, 403)


class AuthRequiredTests(NovaTestCase):
    def test_private_pages_redirect_when_signed_out(self):
        for path in APP_PATHS:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 302, path)
            self.assertIn("/auth/login", response.headers["Location"])
        response = self.client.post("/app/settings", data={})
        self.assertEqual(response.status_code, 403)


class ConfiguredGoogleTests(NovaTestCase):
    extra_config = {
        "GOOGLE_CLIENT_ID": "fake-client-id.apps.googleusercontent.com",
        "GOOGLE_CLIENT_SECRET": "fake-secret-not-real",
        "GOOGLE_REDIRECT_URI": "http://localhost:4000/auth/google/callback",
    }

    def test_credentials_alone_do_not_enable_oauth(self):
        from nova import google_oauth

        status = google_oauth.status(self.app.config)
        self.assertTrue(status.configured)
        self.assertFalse(status.enabled)
        self.assertIsNone(google_oauth.build_authorization_url(self.app.config, "s", "n", "v"))
        response = self.client.get("/auth/google")
        self.assertEqual(response.status_code, 503)
        body = response.get_data(as_text=True)
        self.assertIn("Google sign-in is not enabled yet", body)
        self.assertIn("NOVA_GOOGLE_OAUTH_ENABLED", body)


class EnabledGoogleTests(NovaTestCase):
    extra_config = {
        "GOOGLE_CLIENT_ID": "fake-client-id.apps.googleusercontent.com",
        "GOOGLE_CLIENT_SECRET": "fake-secret-not-real",
        "GOOGLE_REDIRECT_URI": "http://localhost:4000/auth/google/callback",
        "GOOGLE_OAUTH_ENABLED": True,
    }

    def test_enabled_flow_builds_hardened_authorization_url(self):
        from urllib.parse import parse_qs, urlparse

        from nova import google_oauth

        status = google_oauth.status(self.app.config)
        self.assertTrue(status.enabled)
        url = google_oauth.build_authorization_url(self.app.config, "state-x", "nonce-y", "verifier-z")
        self.assertIsNotNone(url)
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        self.assertEqual(query["scope"], ["openid email profile"])
        self.assertEqual(query["state"], ["state-x"])
        self.assertEqual(query["nonce"], ["nonce-y"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertNotIn("youtube", url.lower())
        self.assertNotIn("fake-secret-not-real", url)
        response = self.client.get("/auth/google")
        self.assertEqual(response.status_code, 302)
        self.assertIn("accounts.google.com", response.headers["Location"])


if __name__ == "__main__":
    unittest.main()
