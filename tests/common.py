"""Shared test helpers. Each test gets an isolated temporary database."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import tempfile
import unittest

from nova import create_app

BASE_RATE_LIMITS = {
    "login": {"limit": 100, "window": 900},
    "register": {"limit": 100, "window": 3600},
    "password": {"limit": 100, "window": 900},
    "delete": {"limit": 100, "window": 3600},
    "default": {"limit": 1000, "window": 60},
}

DEFAULT_PASSWORD = "CorrectHorse42"


class NovaTestCase(unittest.TestCase):
    rate_limits = BASE_RATE_LIMITS
    cookie_secure = False
    extra_config: dict = {}

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nova-test-")
        config = {
            "TESTING": True,
            "DATA_DIR": self.tmp,
            "DB_PATH": os.path.join(self.tmp, "nova.db"),
            "SECRET_KEY": "test-secret-key-that-is-long-enough-0123456789",
            "COOKIE_SECURE": self.cookie_secure,
            "RATE_LIMITS": self.rate_limits,
        }
        config.update(self.extra_config)
        self.app = create_app(config)
        self.client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers -----------------------------------------------------------
    def csrf(self, path: str, client=None) -> str:
        client = client or self.client
        response = client.get(path)
        self.assertEqual(response.status_code, 200, f"GET {path} failed")
        match = re.search(
            r'name="csrf_token" value="([^"]+)"', response.get_data(as_text=True)
        )
        self.assertIsNotNone(match, f"no CSRF token on {path}")
        return match.group(1)

    def register(
        self,
        email: str = "creator@example.com",
        password: str = DEFAULT_PASSWORD,
        display_name: str = "Test Creator",
        client=None,
        expect: int = 302,
    ):
        client = client or self.client
        token = self.csrf("/auth/register", client=client)
        response = client.post(
            "/auth/register",
            data={
                "csrf_token": token,
                "display_name": display_name,
                "email": email,
                "password": password,
                "confirm_password": password,
                "accept_terms": "yes",
            },
        )
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True)[:800])
        return response

    def login(
        self,
        email: str = "creator@example.com",
        password: str = DEFAULT_PASSWORD,
        client=None,
        expect: int = 302,
        next_target: str | None = None,
    ):
        client = client or self.client
        token = self.csrf("/auth/login", client=client)
        data = {"csrf_token": token, "email": email, "password": password}
        if next_target is not None:
            data["next"] = next_target
        response = client.post("/auth/login", data=data)
        self.assertEqual(response.status_code, expect, response.get_data(as_text=True)[:800])
        return response

    def db(self):
        connection = sqlite3.connect(self.app.config["DB_PATH"])
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def row(self, sql: str, params: tuple = ()):
        connection = self.db()
        try:
            return connection.execute(sql, params).fetchone()
        finally:
            connection.close()

    def rows(self, sql: str, params: tuple = ()):
        connection = self.db()
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def user_id(self, email: str = "creator@example.com") -> str:
        row = self.row("SELECT id FROM users WHERE email = ?", (email,))
        self.assertIsNotNone(row, f"user {email} not found")
        return row["id"]

    def session_id(self, email: str = "creator@example.com") -> str:
        row = self.row(
            """SELECT s.id FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE u.email = ? AND s.revoked_at IS NULL ORDER BY s.created_at DESC LIMIT 1""",
            (email,),
        )
        self.assertIsNotNone(row)
        return row["id"]

    # -- Phase 2 email helpers --------------------------------------------
    def outbox_messages(self) -> list[dict]:
        import json as _json
        from pathlib import Path as _Path

        directory = _Path(self.tmp) / "outbox"
        if not directory.exists():
            return []
        messages = []
        for path in sorted(directory.glob("*.json")):
            messages.append(_json.loads(path.read_text(encoding="utf-8")))
        return messages

    def outbox_token(self, kind: str) -> str | None:
        """Return the newest raw token of ``kind`` written to the outbox."""
        match_pattern = (
            r"/auth/verify-email/([A-Za-z0-9_\-]+)"
            if kind == "verify"
            else r"/auth/reset-password/([A-Za-z0-9_\-]+)"
        )
        for message in reversed(self.outbox_messages()):
            found = re.search(match_pattern, message.get("body", ""))
            if found:
                return found.group(1)
        return None
