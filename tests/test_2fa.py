"""TOTP two-factor enrolment, sign-in challenge and recovery-code tests."""

from __future__ import annotations

import re
import time
import unittest

from nova import totp
from tests.common import DEFAULT_PASSWORD, NovaTestCase


class TwoFactorTests(NovaTestCase):
    def setUp(self):
        super().setUp()
        self.register()

    # -- helpers ----------------------------------------------------------
    def _secret(self) -> str:
        row = self.row("SELECT totp_secret FROM users")
        self.assertIsNotNone(row["totp_secret"])
        return row["totp_secret"]

    def _start_setup(self):
        token = self.csrf("/app/security")
        response = self.client.post(
            "/app/security/2fa/setup",
            data={"csrf_token": token, "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/app/security/2fa/setup"))
        return self._secret()

    def _enable(self):
        secret = self._start_setup()
        token = self.csrf("/app/security/2fa/setup")
        response = self.client.post(
            "/app/security/2fa/enable",
            data={"csrf_token": token, "code": totp.code_at(secret)},
        )
        self.assertEqual(response.status_code, 200)
        codes = re.findall(r'recovery-code">([0-9A-F\-]+)<', response.get_data(as_text=True))
        self.assertEqual(len(codes), 10)
        self.assertEqual(self.row("SELECT totp_enabled FROM users")["totp_enabled"], 1)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM recovery_codes")["c"], 10)
        return secret, codes

    def _logout(self, client):
        token = self.csrf("/app/security", client=client)
        response = client.post("/auth/logout", data={"csrf_token": token})
        self.assertEqual(response.status_code, 302)

    def _begin_challenge(self, client):
        response = self.login(client=client)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/auth/2fa"))
        self.assertIsNone(client.get_cookie("nova_session"))
        self.assertIsNotNone(client.get_cookie("nova_login"))
        return self.csrf("/auth/2fa", client=client)

    # -- enrolment --------------------------------------------------------
    def test_setup_requires_password_and_a_valid_first_code(self):
        token = self.csrf("/app/security")
        response = self.client.post(
            "/app/security/2fa/setup", data={"csrf_token": token, "password": "WrongPassword"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(self.row("SELECT totp_secret FROM users")["totp_secret"])

        secret = self._start_setup()
        token = self.csrf("/app/security/2fa/setup")
        response = self.client.post(
            "/app/security/2fa/enable", data={"csrf_token": token, "code": "000000"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row("SELECT totp_enabled FROM users")["totp_enabled"], 0)
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM recovery_codes")["c"], 0)
        # The secret remains for a retry and is not yet trusted.
        self.assertEqual(self._secret(), secret)

    def test_setup_page_shows_secret_and_provisioning_uri(self):
        secret = self._start_setup()
        page = self.client.get("/app/security/2fa/setup")
        html = page.get_data(as_text=True)
        self.assertEqual(page.status_code, 200)
        self.assertIn(totp.group_secret(secret), html)
        self.assertIn("otpauth://totp/", html)

    def test_recovery_codes_are_hashed_not_plaintext(self):
        _secret, codes = self._enable()
        stored = [row["code_hash"] for row in self.rows("SELECT code_hash FROM recovery_codes")]
        self.assertEqual(len(stored), 10)
        for plain in codes:
            for hashed in stored:
                self.assertNotIn(plain.replace("-", ""), hashed)
                self.assertTrue(hashed.startswith("sha256$"))

    # -- sign-in challenge ------------------------------------------------
    def test_login_requires_second_factor_and_accepts_current_code(self):
        secret, _codes = self._enable()
        other = self.app.test_client()
        csrf = self._begin_challenge(other)
        response = other.post(
            "/auth/2fa",
            data={"csrf_token": csrf, "code": totp.code_at(secret, time.time() + 30)},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/app/overview"))
        self.assertIsNotNone(other.get_cookie("nova_session"))
        self.assertEqual(other.get("/app/overview").status_code, 200)
        self.assertEqual(
            self.row("SELECT COUNT(*) AS c FROM audit_log WHERE event='login.success'")["c"], 1
        )

    def test_wrong_code_keeps_user_signed_out(self):
        secret, _codes = self._enable()
        other = self.app.test_client()
        csrf = self._begin_challenge(other)
        response = other.post("/auth/2fa", data={"csrf_token": csrf, "code": "000000"})
        self.assertEqual(response.status_code, 401)
        self.assertIsNone(other.get_cookie("nova_session"))
        self.assertEqual(other.get("/app/overview").status_code, 302)
        self.assertEqual(
            self.row("SELECT COUNT(*) AS c FROM audit_log WHERE event='login.2fa_failed'")["c"], 1
        )

    def test_accepted_code_cannot_be_replayed(self):
        secret, _codes = self._enable()
        other = self.app.test_client()
        self._begin_challenge(other)
        code = totp.code_at(secret, time.time() + 30)
        token = self.csrf("/auth/2fa", client=other)
        first = other.post("/auth/2fa", data={"csrf_token": token, "code": code})
        self.assertEqual(first.status_code, 302)
        self._logout(other)

        self._begin_challenge(other)
        token = self.csrf("/auth/2fa", client=other)
        replay = other.post("/auth/2fa", data={"csrf_token": token, "code": code})
        self.assertEqual(replay.status_code, 401)

    def test_recovery_code_works_once(self):
        _secret, codes = self._enable()
        other = self.app.test_client()
        self._begin_challenge(other)
        token = self.csrf("/auth/2fa", client=other)
        response = other.post("/auth/2fa", data={"csrf_token": token, "code": codes[0]})
        self.assertEqual(response.status_code, 302)
        self.assertIsNotNone(other.get_cookie("nova_session"))
        self.assertEqual(
            self.row("SELECT COUNT(*) AS c FROM recovery_codes WHERE used_at IS NOT NULL")["c"], 1
        )
        self._logout(other)

        self._begin_challenge(other)
        token = self.csrf("/auth/2fa", client=other)
        replay = other.post("/auth/2fa", data={"csrf_token": token, "code": codes[0]})
        self.assertEqual(replay.status_code, 401)

    def test_disabling_requires_password_and_code(self):
        secret, _codes = self._enable()
        token = self.csrf("/app/security")
        wrong = self.client.post(
            "/app/security/2fa/disable",
            data={"csrf_token": token, "password": "WrongPassword", "code": totp.code_at(secret, time.time() + 30)},
        )
        self.assertEqual(wrong.status_code, 302)
        self.assertEqual(self.row("SELECT totp_enabled FROM users")["totp_enabled"], 1)

        token = self.csrf("/app/security")
        response = self.client.post(
            "/app/security/2fa/disable",
            data={
                "csrf_token": token,
                "password": DEFAULT_PASSWORD,
                "code": totp.code_at(secret, time.time() + 30),
            },
        )
        self.assertEqual(response.status_code, 302)
        user = self.row("SELECT totp_secret, totp_enabled FROM users")
        self.assertEqual(user["totp_enabled"], 0)
        self.assertIsNone(user["totp_secret"])
        self.assertEqual(self.row("SELECT COUNT(*) AS c FROM recovery_codes")["c"], 0)

    def test_secret_is_absent_from_export_and_audit_events(self):
        self._enable()
        token = self.csrf("/app/security")
        exported = self.client.post("/app/security/export", data={"csrf_token": token})
        raw = exported.get_data(as_text=True)
        self.assertNotIn(self._secret(), raw)
        self.assertNotIn("totp_secret", raw)
        for row in self.rows("SELECT detail FROM audit_log"):
            self.assertNotIn(self._secret(), row["detail"])


if __name__ == "__main__":
    unittest.main()
