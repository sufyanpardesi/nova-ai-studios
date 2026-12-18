from __future__ import annotations

from pathlib import Path

import json
import smtplib
from unittest.mock import patch

from nova import db, emailer
try:
    from .common import NovaTestCase
except ImportError:
    from tests.common import NovaTestCase


class _FakeSMTP:
    """Mock SMTP context manager that records calls but never touches network."""

    instances = []
    behavior = "ok"  # ok | auth_error | timeout | connect_error | send_error

    def __init__(self, host, port, timeout=15):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.ehlo_calls = 0
        self.started_tls = False
        self.login_args = None
        self.sent_messages = []
        self.closed = False
        _FakeSMTP.instances.append(self)
        if _FakeSMTP.behavior == "connect_error":
            raise OSError("connection refused")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.closed = True
        return False

    def ehlo(self):
        self.ehlo_calls += 1

    def starttls(self):
        if _FakeSMTP.behavior == "timeout":
            raise TimeoutError("tls timeout")
        self.started_tls = True

    def login(self, username, password):
        if _FakeSMTP.behavior == "auth_error":
            raise smtplib.SMTPAuthenticationError(535, b"Authentication failed")
        if _FakeSMTP.behavior == "timeout":
            raise TimeoutError("login timeout")
        self.login_args = (username, password)

    def send_message(self, message):
        if _FakeSMTP.behavior == "send_error":
            raise smtplib.SMTPException("send failed")
        if _FakeSMTP.behavior == "timeout":
            raise TimeoutError("send timeout")
        self.sent_messages.append(message)


def _smtp_config(**overrides):
    base = {
        "EMAIL_BACKEND": "smtp",
        "SMTP_HOST": "smtp.gmail.com",
        "SMTP_PORT": 587,
        "SMTP_USERNAME": "owner@gmail.com",
        "SMTP_APP_PASSWORD": "app-password-placeholder",
        "MAIL_FROM_ADDRESS": "owner@gmail.com",
        "MAIL_FROM_NAME": "NOVA AI Studios",
        "SMTP_TIMEOUT": 15,
        "SMTP_USE_TLS": True,
        "DATA_DIR": None,
    }
    base.update(overrides)
    return base


class GmailSmtpUnitTests(NovaTestCase):
    def setUp(self):
        super().setUp()
        _FakeSMTP.instances = []
        _FakeSMTP.behavior = "ok"

    def test_status_reports_missing_smtp_config(self):
        cfg = _smtp_config(SMTP_APP_PASSWORD="")
        st = emailer.status(cfg)
        self.assertEqual(st.backend, "smtp")
        self.assertFalse(st.configured)
        self.assertIn("not fully configured", st.detail.lower())

    def test_status_reports_configured_smtp(self):
        cfg = _smtp_config()
        st = emailer.status(cfg)
        self.assertTrue(st.configured)
        self.assertIn("smtp.gmail.com", st.detail)

    def test_successful_smtp_delivery_uses_starttls_and_auth(self):
        cfg = _smtp_config(DATA_DIR=self.tmp)
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            result = emailer.send_email(cfg, "sufyanpardasi9@gmail.com", "Subject", "plain body", html="<p>html</p>")
        self.assertTrue(result.delivered)
        self.assertEqual(result.backend, "smtp")
        self.assertEqual(len(_FakeSMTP.instances), 1)
        smtp = _FakeSMTP.instances[0]
        self.assertEqual((smtp.host, smtp.port, smtp.timeout), ("smtp.gmail.com", 587, 15))
        self.assertTrue(smtp.started_tls)
        self.assertEqual(smtp.login_args, ("owner@gmail.com", "app-password-placeholder"))
        self.assertEqual(len(smtp.sent_messages), 1)
        msg = smtp.sent_messages[0]
        self.assertEqual(msg["To"], "sufyanpardasi9@gmail.com")
        self.assertIn("NOVA AI Studios", msg["From"])
        self.assertIn("owner@gmail.com", msg["From"])
        self.assertEqual(msg.get_content_type(), "multipart/alternative")
        parts = list(msg.walk())
        plain = [p.get_content() for p in parts if p.get_content_type() == "text/plain"]
        html = [p.get_content() for p in parts if p.get_content_type() == "text/html"]
        self.assertTrue(any("plain body" in p for p in plain))
        self.assertTrue(any("html" in p for p in html))

    def test_missing_credentials_fall_back_to_local_outbox(self):
        cfg = _smtp_config(DATA_DIR=self.tmp, SMTP_APP_PASSWORD="")
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            result = emailer.send_email(cfg, "user@example.com", "Subject", "body")
        self.assertTrue(result.delivered)
        self.assertEqual(result.backend, "outbox")
        self.assertEqual(_FakeSMTP.instances, [])
        files = list((Path(self.tmp) / "outbox").glob("*.json"))
        self.assertEqual(len(files), 1)
        payload = json.loads(files[0].read_text())
        self.assertEqual(payload["reason"], "smtp_not_configured_fallback")

    def test_smtp_auth_failure_preserves_outbox_but_not_marked_delivered(self):
        _FakeSMTP.behavior = "auth_error"
        cfg = _smtp_config(DATA_DIR=self.tmp)
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            result = emailer.send_email(cfg, "user@example.com", "Subject", "body")
        self.assertFalse(result.delivered)
        self.assertEqual(result.backend, "smtp")
        self.assertIn("preserved to local outbox", result.detail.lower())
        files = list((Path(self.tmp) / "outbox").glob("*.json"))
        self.assertEqual(len(files), 1)
        payload = json.loads(files[0].read_text())
        self.assertEqual(payload["reason"], "smtp_failed_fallback")

    def test_smtp_timeout_preserves_outbox_but_not_marked_delivered(self):
        _FakeSMTP.behavior = "timeout"
        cfg = _smtp_config(DATA_DIR=self.tmp)
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            result = emailer.send_email(cfg, "user@example.com", "Subject", "body")
        self.assertFalse(result.delivered)
        self.assertEqual(result.backend, "smtp")
        self.assertIn("preserved", result.detail.lower())
        self.assertEqual(len(list((Path(self.tmp) / "outbox").glob("*.json"))), 1)

    def test_smtp_connection_failure_preserves_outbox_but_not_marked_delivered(self):
        _FakeSMTP.behavior = "connect_error"
        cfg = _smtp_config(DATA_DIR=self.tmp)
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            result = emailer.send_email(cfg, "user@example.com", "Subject", "body")
        self.assertFalse(result.delivered)
        self.assertEqual(result.backend, "smtp")
        self.assertIn("preserved", result.detail.lower())
        self.assertEqual(len(list((Path(self.tmp) / "outbox").glob("*.json"))), 1)

    def test_smtp_failure_does_not_expose_secret_in_result(self):
        _FakeSMTP.behavior = "auth_error"
        secret = "super-secret-app-password"
        cfg = _smtp_config(DATA_DIR=self.tmp, SMTP_APP_PASSWORD=secret)
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            result = emailer.send_email(cfg, "user@example.com", "Subject", "body")
        self.assertNotIn(secret, result.detail)
        self.assertNotIn(secret, str(result))


class GmailSmtpFlowTests(NovaTestCase):
    extra_config = {
        "EMAIL_BACKEND": "smtp",
        "SMTP_HOST": "smtp.gmail.com",
        "SMTP_PORT": 587,
        "SMTP_USERNAME": "owner@gmail.com",
        "SMTP_APP_PASSWORD": "app-password-placeholder",
        "MAIL_FROM_ADDRESS": "owner@gmail.com",
        "MAIL_FROM_NAME": "NOVA AI Studios",
        "SMTP_TIMEOUT": 15,
        "SMTP_USE_TLS": True,
    }

    def setUp(self):
        super().setUp()
        _FakeSMTP.instances = []
        _FakeSMTP.behavior = "ok"

    def _smtp_app(self):
        return self.app

    def test_registration_sends_verification_email_via_smtp(self):
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            response = self.register(email="sufyanpardasi9@gmail.com")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(_FakeSMTP.instances), 1)
        msg = _FakeSMTP.instances[0].sent_messages[0]
        self.assertEqual(msg["To"], "sufyanpardasi9@gmail.com")
        self.assertIn("Verify", msg["Subject"])
        body = msg.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("/auth/verify-email/", body)
        self.assertIn("24 hours", body)

    def test_resend_verification_uses_smtp(self):
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            self.register(email="sufyanpardasi9@gmail.com")
        _FakeSMTP.instances = []
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            token = self.csrf("/app/security")
            response = self.client.post("/auth/verify-email/resend", data={"csrf_token": token})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(_FakeSMTP.instances), 1)
        msg = _FakeSMTP.instances[0].sent_messages[0]
        self.assertEqual(msg["To"], "sufyanpardasi9@gmail.com")

    def test_password_reset_sends_email_via_smtp(self):
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            self.register(email="sufyanpardasi9@gmail.com")
        # use a fresh logged-out client for forgot-password (guest-only route)
        client = self.app.test_client()
        _FakeSMTP.instances = []
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            token = self.csrf("/auth/forgot-password", client=client)
            response = client.post(
                "/auth/forgot-password",
                data={"csrf_token": token, "email": "sufyanpardasi9@gmail.com"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(_FakeSMTP.instances), 1)
        msg = _FakeSMTP.instances[0].sent_messages[0]
        self.assertIn("Reset", msg["Subject"])
        body = msg.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("/auth/reset-password/", body)
        self.assertIn("30 minutes", body)

    def test_smtp_failure_does_not_mark_verification_sent_as_success(self):
        _FakeSMTP.behavior = "auth_error"
        with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
            response = self.register(email="sufyanpardasi9@gmail.com")
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            user = db.query_one("SELECT * FROM users WHERE email = ?", ("sufyanpardasi9@gmail.com",))
            events = db.query_all("SELECT event FROM audit_log WHERE user_id = ? ORDER BY id DESC", (user["id"],))
            event_names = [r["event"] for r in events]
            self.assertIn("email.verification_failed", event_names)
            self.assertNotIn("email.verification_sent", event_names)
        # message preserved to outbox for recovery but not "delivered"
        outbox = list((Path(self.tmp) / "outbox").glob("*.json"))
        self.assertEqual(len(outbox), 1)

    def test_no_secret_leakage_in_logs_on_smtp_failure(self):
        _FakeSMTP.behavior = "auth_error"
        secret = "app-password-placeholder"
        with self.assertLogs("nova", level="INFO") as captured:
            import logging
            logging.getLogger("nova").error("smtp test marker")
            with patch("nova.emailer.smtplib.SMTP", _FakeSMTP):
                self.register(email="user@example.com")
        joined = "\n".join(captured.output)
        self.assertNotIn(secret, joined)
