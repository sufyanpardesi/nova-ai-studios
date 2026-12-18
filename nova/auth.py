"""Account, password and server-side session handling.

Sessions are opaque random tokens. Only a SHA-256 hash is stored in SQLite, so
a database leak does not expose live session cookies.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Callable

from flask import current_app, flash, g, redirect, request, url_for

from . import db, totp
from .security import ip_hash, limiter, rotate_csrf

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 64
SCRYPT_MAXMEM = 128 * 1024 * 1024

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,24}$")
COMMON_PASSWORDS = {
    "password", "password1", "password12", "password123", "1234567890",
    "qwertyuiop", "qwerty123", "letmein123", "admin12345", "welcome123",
    "iloveyou1", "nova12345", "novaaisudio", "changeme123", "abc123456",
}
LOCALES = {"en": "English", "ur": "اردو (Urdu)", "ar": "العربية (Arabic)"}
TIMEZONES = {
    "UTC": "UTC",
    "Asia/Karachi": "Karachi (UTC+5)",
    "Asia/Dubai": "Dubai (UTC+4)",
    "Asia/Riyadh": "Riyadh (UTC+3)",
    "Asia/Kolkata": "Kolkata (UTC+5:30)",
    "Europe/London": "London",
    "America/New_York": "New York",
    "America/Los_Angeles": "Los Angeles",
}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value.encode("ascii"))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
        maxmem=SCRYPT_MAXMEM,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, salt_s, digest_s = encoded.split("$", 5)
        if scheme != "scrypt":
            return False
        n, r, p = int(n_s), int(r_s), int(p_s)
        if not (2**13 <= n <= 2**16 and 1 <= r <= 16 and 1 <= p <= 4):
            return False
        expected = _unb64(digest_s)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=_unb64(salt_s),
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
            maxmem=SCRYPT_MAXMEM,
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


_DUMMY_HASH: str | None = None


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("nova-dummy-password-not-in-use")
    return _DUMMY_HASH


def normalize_email(email: str) -> str:
    return email.strip().lower()


def valid_email(email: str) -> bool:
    return bool(email) and len(email) <= 254 and bool(EMAIL_RE.match(email))


def clean_display_name(name: str) -> str:
    name = " ".join(name.replace("\x00", " ").split())
    return name[:60]


def validate_display_name(name: str) -> str | None:
    cleaned = clean_display_name(name)
    if len(cleaned) < 2:
        return "Display name must be at least 2 characters."
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        return "Display name contains unsupported characters."
    return None


def password_errors(password: str, email: str = "") -> list[str]:
    errors: list[str] = []
    if len(password) < 10:
        errors.append("Password must be at least 10 characters long.")
    if len(password) > 128:
        errors.append("Password must be 128 characters or fewer.")
    if password.strip() == "":
        errors.append("Password cannot be only spaces.")
    lowered = password.lower()
    local_part = email.split("@", 1)[0].lower() if "@" in email else ""
    if lowered in COMMON_PASSWORDS:
        errors.append("That password is too common. Choose something unique.")
    if local_part and len(local_part) >= 4 and local_part in lowered:
        errors.append("Password must not contain your email name.")
    return errors


def get_user_by_email(email: str):
    return db.query_one("SELECT * FROM users WHERE email = ?", (normalize_email(email),))


def get_user(user_id: str):
    return db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))


def create_user(email: str, password: str, display_name: str, ip: str) -> str:
    """Create user + profile + settings + audit row atomically. Returns user id."""

    email = normalize_email(email)
    now = db.utc_now()
    user_id = "usr_" + uuid.uuid4().hex
    password_hash = hash_password(password)
    conn = db.get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """INSERT INTO users
               (id, email, password_hash, password_auth_enabled, email_verified,
                status, password_changed_at, created_at, updated_at)
               VALUES (?, ?, ?, 1, 0, 'active', ?, ?, ?)""",
            (user_id, email, password_hash, now, now, now),
        )
        conn.execute(
            "INSERT INTO profiles (user_id, display_name, bio, locale, timezone, updated_at) VALUES (?, ?, '', 'en', 'UTC', ?)",
            (user_id, clean_display_name(display_name), now),
        )
        conn.execute(
            "INSERT INTO user_settings (user_id, theme, email_notifications, default_upload_privacy, updated_at) VALUES (?, 'dark', 0, 'private', ?)",
            (user_id, now),
        )
        conn.execute(
            "INSERT INTO audit_log (user_id, event, detail, ip_hash, created_at) VALUES (?, 'account.created', ?, ?, ?)",
            (user_id, "Account created with email and password (interim method).", ip_hash(ip), now),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return user_id


def authenticate(email: str, password: str):
    user = get_user_by_email(email)
    if user is None:
        verify_password(password, _dummy_hash())
        return None
    if user["status"] != "active":
        return None
    if not verify_password(password, user["password_hash"]):
        return None
    return user


def create_session(user_id: str, ip: str, user_agent: str, auth_method: str = "password") -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    session_id = "ses_" + uuid.uuid4().hex
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat(timespec="seconds")
    expires = (now_dt + timedelta(seconds=current_app.config["SESSION_TTL_SECONDS"])).isoformat(
        timespec="seconds"
    )
    db.execute(
        """INSERT INTO sessions
           (id, user_id, token_hash, created_at, last_seen_at, expires_at, revoked_at,
            auth_method, ip_hash, user_agent)
           VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)""",
        (
            session_id,
            user_id,
            hashlib.sha256(token.encode("utf-8")).hexdigest(),
            now,
            now,
            expires,
            (auth_method or "password")[:32],
            ip_hash(ip),
            (user_agent or "")[:300],
        ),
    )
    return token, session_id


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def load_session() -> None:
    g.user = None
    g.auth_session = None
    g.auth_cookie_invalid = False

    name = current_app.config["AUTH_COOKIE_NAME"]
    token = request.cookies.get(name, "")
    if not token:
        return

    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    row = db.query_one(
        """SELECT s.*, u.email, u.status AS user_status, u.created_at AS user_created_at,
                  u.email_verified, u.totp_enabled, u.password_auth_enabled,
                  p.display_name
           FROM sessions s
           JOIN users u ON u.id = s.user_id
           LEFT JOIN profiles p ON p.user_id = u.id
           WHERE s.token_hash = ?""",
        (token_hash,),
    )
    now_dt = datetime.now(timezone.utc)
    if row is None:
        g.auth_cookie_invalid = True
        return
    if row["revoked_at"] is not None or row["user_status"] != "active":
        g.auth_cookie_invalid = True
        return
    try:
        expires = _parse(row["expires_at"])
        last_seen = _parse(row["last_seen_at"])
    except ValueError:
        g.auth_cookie_invalid = True
        return
    idle_limit = timedelta(seconds=current_app.config["SESSION_IDLE_SECONDS"])
    if now_dt >= expires or now_dt - last_seen > idle_limit:
        db.execute(
            "UPDATE sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (now_dt.isoformat(timespec="seconds"), row["id"]),
        )
        g.auth_cookie_invalid = True
        return

    g.auth_session = row
    g.user = {
        "id": row["user_id"],
        "email": row["email"],
        "display_name": row["display_name"] or "",
        "status": row["user_status"],
        "created_at": row["user_created_at"],
        "email_verified": bool(row["email_verified"]),
        "totp_enabled": bool(row["totp_enabled"]),
        "password_auth_enabled": bool(row["password_auth_enabled"]),
    }
    if now_dt - last_seen > timedelta(seconds=60):
        db.execute(
            "UPDATE sessions SET last_seen_at = ? WHERE id = ?",
            (now_dt.isoformat(timespec="seconds"), row["id"]),
        )


def set_auth_cookie(response, token: str):
    secure = bool(current_app.config.get("COOKIE_SECURE"))
    response.set_cookie(
        current_app.config["AUTH_COOKIE_NAME"],
        token,
        max_age=current_app.config["SESSION_TTL_SECONDS"],
        httponly=True,
        samesite="Lax",
        secure=secure,
        path="/",
    )


def clear_auth_cookie(response):
    secure = bool(current_app.config.get("COOKIE_SECURE"))
    response.delete_cookie(
        current_app.config["AUTH_COOKIE_NAME"],
        path="/",
        httponly=True,
        samesite="Lax",
        secure=secure,
    )


def revoke_session(session_id: str, user_id: str) -> bool:
    cursor = db.execute(
        "UPDATE sessions SET revoked_at = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
        (db.utc_now(), session_id, user_id),
    )
    return cursor.rowcount == 1


def revoke_other_sessions(user_id: str, keep_session_id: str) -> int:
    cursor = db.execute(
        "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND id != ? AND revoked_at IS NULL",
        (db.utc_now(), user_id, keep_session_id),
    )
    return cursor.rowcount


# ---------------------------------------------------------------------------
# Phase 2: one-time tokens, login challenges, 2FA and Google account linking
# ---------------------------------------------------------------------------

TOKEN_VERIFY_EMAIL = "verify_email"
TOKEN_RESET_PASSWORD = "reset_password"
EMAIL_PURPOSES = {TOKEN_VERIFY_EMAIL, TOKEN_RESET_PASSWORD}


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_email_token(user_id: str, purpose: str, ttl_seconds: int) -> str:
    if purpose not in EMAIL_PURPOSES:
        raise ValueError("unsupported token purpose")
    raw = secrets.token_urlsafe(32)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat(timespec="seconds")
    expires = (now_dt + timedelta(seconds=ttl_seconds)).isoformat(timespec="seconds")
    conn = db.get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """UPDATE email_tokens SET used_at = ?
               WHERE user_id = ? AND purpose = ? AND used_at IS NULL""",
            (now, user_id, purpose),
        )
        conn.execute(
            """INSERT INTO email_tokens
               (id, user_id, purpose, token_hash, created_at, expires_at, used_at)
               VALUES (?, ?, ?, ?, ?, ?, NULL)""",
            ("tok_" + uuid.uuid4().hex, user_id, purpose, token_digest(raw), now, expires),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return raw


def consume_email_token(raw: str, purpose: str):
    """Atomically mark a token used and return its row, or None."""
    if not raw or purpose not in EMAIL_PURPOSES:
        return None
    now = db.utc_now()
    conn = db.get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT * FROM email_tokens
               WHERE token_hash = ? AND purpose = ? AND used_at IS NULL AND expires_at > ?""",
            (token_digest(raw), purpose, now),
        ).fetchone()
        if row is not None:
            cursor = conn.execute(
                "UPDATE email_tokens SET used_at = ? WHERE id = ? AND used_at IS NULL",
                (now, row["id"]),
            )
            if cursor.rowcount != 1:
                row = None
        conn.commit()
        return row
    except Exception:
        conn.rollback()
        raise


def mark_email_verified(user_id: str) -> None:
    now = db.utc_now()
    db.execute(
        """UPDATE users SET email_verified = 1, email_verified_at = ?, updated_at = ?
           WHERE id = ?""",
        (now, now, user_id),
    )


def set_password(user_id: str, password: str) -> None:
    now = db.utc_now()
    db.execute(
        """UPDATE users SET password_hash = ?, password_auth_enabled = 1,
           password_changed_at = ?, updated_at = ? WHERE id = ?""",
        (hash_password(password), now, now, user_id),
    )


def revoke_all_sessions(user_id: str) -> int:
    cursor = db.execute(
        "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
        (db.utc_now(), user_id),
    )
    return cursor.rowcount


def rotate_session(
    user_id: str,
    old_session_id: str | None,
    ip: str,
    user_agent: str,
    auth_method: str = "password",
) -> str:
    """Revoke the current session and issue a fresh opaque token."""
    if old_session_id:
        revoke_session(old_session_id, user_id)
    token, _session_id = create_session(user_id, ip, user_agent, auth_method)
    return token


def _challenge_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_login_challenge(user_id: str, ip: str, user_agent: str) -> str:
    token = secrets.token_urlsafe(32)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat(timespec="seconds")
    expires = (
        now_dt + timedelta(seconds=current_app.config["LOGIN_CHALLENGE_TTL_SECONDS"])
    ).isoformat(timespec="seconds")
    db.execute(
        """INSERT INTO login_challenges
           (id, user_id, token_hash, created_at, expires_at, attempts, consumed_at, ip_hash, user_agent)
           VALUES (?, ?, ?, ?, ?, 0, NULL, ?, ?)""",
        (
            "chl_" + uuid.uuid4().hex,
            user_id,
            _challenge_hash(token),
            now,
            expires,
            ip_hash(ip),
            (user_agent or "")[:300],
        ),
    )
    return token


def load_login_challenge() -> None:
    g.login_challenge = None
    g.login_cookie_invalid = False
    token = request.cookies.get(current_app.config["LOGIN_COOKIE_NAME"], "")
    if not token:
        return
    row = db.query_one(
        """SELECT c.*, u.email, u.status AS user_status, u.totp_enabled,
                  u.password_auth_enabled, p.display_name
           FROM login_challenges c
           JOIN users u ON u.id = c.user_id
           LEFT JOIN profiles p ON p.user_id = u.id
           WHERE c.token_hash = ?""",
        (_challenge_hash(token),),
    )
    if row is None or row["consumed_at"] is not None or row["user_status"] != "active":
        g.login_cookie_invalid = True
        return
    if row["expires_at"] <= db.utc_now() or int(row["attempts"]) >= 5:
        g.login_cookie_invalid = True
        return
    g.login_challenge = row


def register_challenge_failure(challenge_id: str) -> int:
    cursor = db.execute(
        "UPDATE login_challenges SET attempts = attempts + 1 WHERE id = ? AND consumed_at IS NULL",
        (challenge_id,),
    )
    row = db.query_one("SELECT attempts FROM login_challenges WHERE id = ?", (challenge_id,))
    attempts = int(row["attempts"]) if row else 5
    if attempts >= 5:
        db.execute(
            "UPDATE login_challenges SET consumed_at = ? WHERE id = ?",
            (db.utc_now(), challenge_id),
        )
    return attempts


def consume_login_challenge(challenge_id: str, user_id: str) -> bool:
    cursor = db.execute(
        """UPDATE login_challenges SET consumed_at = ?
           WHERE id = ? AND user_id = ? AND consumed_at IS NULL""",
        (db.utc_now(), challenge_id, user_id),
    )
    return cursor.rowcount == 1


def set_login_cookie(response, token: str) -> None:
    response.set_cookie(
        current_app.config["LOGIN_COOKIE_NAME"],
        token,
        max_age=current_app.config["LOGIN_CHALLENGE_TTL_SECONDS"],
        httponly=True,
        samesite="Lax",
        secure=bool(current_app.config.get("COOKIE_SECURE")),
        path="/",
    )


def clear_login_cookie(response) -> None:
    response.delete_cookie(
        current_app.config["LOGIN_COOKIE_NAME"],
        path="/",
        httponly=True,
        samesite="Lax",
        secure=bool(current_app.config.get("COOKIE_SECURE")),
    )


def _hash_recovery_code(code: str) -> str:
    normalized = "".join(ch for ch in (code or "").upper() if ch.isalnum())
    salt = secrets.token_hex(16)
    digest = hashlib.sha256((salt + normalized).encode("utf-8")).hexdigest()
    return f"sha256${salt}${digest}"


def _check_recovery_code(code: str, stored: str) -> bool:
    try:
        scheme, salt, digest = stored.split("$", 2)
        if scheme != "sha256":
            return False
        normalized = "".join(ch for ch in (code or "").upper() if ch.isalnum())
        actual = hashlib.sha256((salt + normalized).encode("utf-8")).hexdigest()
        return hmac.compare_digest(actual, digest)
    except (ValueError, TypeError):
        return False


def generate_recovery_codes(user_id: str, count: int = 10) -> list[str]:
    plain: list[str] = []
    now = db.utc_now()
    conn = db.get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))
        for _ in range(count):
            raw = secrets.token_hex(5).upper()
            pretty = f"{raw[:5]}-{raw[5:]}"
            conn.execute(
                """INSERT INTO recovery_codes (id, user_id, code_hash, created_at, used_at)
                   VALUES (?, ?, ?, ?, NULL)""",
                ("rc_" + uuid.uuid4().hex, user_id, _hash_recovery_code(pretty), now),
            )
            plain.append(pretty)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return plain


def verify_recovery_code(user_id: str, code: str) -> bool:
    normalized = "".join(ch for ch in (code or "").upper() if ch.isalnum())
    if len(normalized) < 8:
        return False
    rows = db.query_all(
        "SELECT id, code_hash FROM recovery_codes WHERE user_id = ? AND used_at IS NULL",
        (user_id,),
    )
    for row in rows:
        if _check_recovery_code(code, row["code_hash"]):
            cursor = db.execute(
                "UPDATE recovery_codes SET used_at = ? WHERE id = ? AND used_at IS NULL",
                (db.utc_now(), row["id"]),
            )
            return cursor.rowcount == 1
    return False


def begin_totp_setup(user_id: str) -> str:
    user = get_user(user_id)
    if user is None:
        raise LookupError("user not found")
    if user["totp_enabled"]:
        raise ValueError("2FA is already enabled")
    secret = totp.generate_secret()
    db.execute(
        """UPDATE users SET totp_secret = ?, totp_enabled = 0, totp_confirmed_at = NULL,
           totp_last_step = 0, updated_at = ? WHERE id = ?""",
        (secret, db.utc_now(), user_id),
    )
    return secret


def activate_totp(user_id: str, code: str) -> list[str]:
    user = get_user(user_id)
    if user is None or not user["totp_secret"]:
        raise ValueError("Start 2FA setup first.")
    if user["totp_enabled"]:
        raise ValueError("2FA is already enabled.")
    step = totp.verify(user["totp_secret"], code, minimum_step=0)
    if step is None:
        raise ValueError("That authenticator code is not valid. Check your device clock.")
    now = db.utc_now()
    db.execute(
        """UPDATE users SET totp_enabled = 1, totp_confirmed_at = ?, totp_last_step = ?,
           updated_at = ? WHERE id = ?""",
        (now, step, now, user_id),
    )
    return generate_recovery_codes(user_id)


def disable_totp(user_id: str) -> None:
    db.execute(
        """UPDATE users SET totp_secret = NULL, totp_enabled = 0, totp_confirmed_at = NULL,
           totp_last_step = 0, updated_at = ? WHERE id = ?""",
        (db.utc_now(), user_id),
    )
    db.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))


def verify_second_factor(user_id: str, code: str) -> str | None:
    """Return 'totp' or 'recovery' when valid, else None. Consumes the factor."""
    user = get_user(user_id)
    if user is None or not user["totp_enabled"] or not user["totp_secret"]:
        return None
    supplied = "".join((code or "").split())
    if len(supplied) == totp.DIGITS and supplied.isdigit():
        step = totp.verify(
            user["totp_secret"], supplied, minimum_step=int(user["totp_last_step"] or 0)
        )
        if step is not None:
            db.execute(
                "UPDATE users SET totp_last_step = ?, updated_at = ? WHERE id = ?",
                (step, db.utc_now(), user_id),
            )
            return "totp"
        return None
    if verify_recovery_code(user_id, supplied):
        return "recovery"
    return None


def create_oauth_state(mode: str, user_id: str | None, next_path: str = "") -> tuple[str, str, str]:
    if mode not in {"login", "link"}:
        raise ValueError("unsupported OAuth mode")
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)[:96]
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat(timespec="seconds")
    expires = (
        now_dt + timedelta(seconds=current_app.config["OAUTH_STATE_TTL_SECONDS"])
    ).isoformat(timespec="seconds")
    db.execute(
        """INSERT INTO oauth_states
           (id, state_hash, nonce, code_verifier, mode, user_id, next_path, created_at, expires_at, used_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
        (
            "ost_" + uuid.uuid4().hex,
            token_digest(state),
            nonce,
            verifier,
            mode,
            user_id,
            next_path[:300],
            now,
            expires,
        ),
    )
    return state, nonce, verifier


def consume_oauth_state(state: str):
    if not state:
        return None
    now = db.utc_now()
    conn = db.get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT * FROM oauth_states
               WHERE state_hash = ? AND used_at IS NULL AND expires_at > ?""",
            (token_digest(state), now),
        ).fetchone()
        if row is not None:
            cursor = conn.execute(
                "UPDATE oauth_states SET used_at = ? WHERE id = ? AND used_at IS NULL",
                (now, row["id"]),
            )
            if cursor.rowcount != 1:
                row = None
        conn.commit()
        return row
    except Exception:
        conn.rollback()
        raise


def find_email_token(raw: str, purpose: str):
    if not raw:
        return None
    return db.query_one(
        """SELECT * FROM email_tokens
           WHERE token_hash = ? AND purpose = ? AND used_at IS NULL AND expires_at > ?
           ORDER BY created_at DESC LIMIT 1""",
        (token_digest(raw), purpose, db.utc_now()),
    )


def create_google_user(email: str, display_name: str, ip: str) -> str:
    """Create a password-less (random unusable hash) Google account."""
    email = normalize_email(email)
    now = db.utc_now()
    user_id = "usr_" + uuid.uuid4().hex
    conn = db.get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """INSERT INTO users
               (id, email, password_hash, password_auth_enabled, email_verified,
                email_verified_at, status, password_changed_at, created_at, updated_at)
               VALUES (?, ?, ?, 0, 1, ?, 'active', ?, ?, ?)""",
            (user_id, email, hash_password(secrets.token_urlsafe(48)), now, now, now, now),
        )
        conn.execute(
            """INSERT INTO profiles (user_id, display_name, bio, locale, timezone, updated_at)
               VALUES (?, ?, '', 'en', 'UTC', ?)""",
            (user_id, clean_display_name(display_name or email.split("@")[0]), now),
        )
        conn.execute(
            """INSERT INTO user_settings
               (user_id, theme, email_notifications, default_upload_privacy, updated_at)
               VALUES (?, 'dark', 0, 'private', ?)""",
            (user_id, now),
        )
        conn.execute(
            "INSERT INTO audit_log (user_id, event, detail, ip_hash, created_at) VALUES (?, 'account.created', ?, ?, ?)",
            (user_id, "Account created with Google sign-in.", ip_hash(ip), now),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return user_id


def google_connection_for_subject(subject: str):
    return db.query_one(
        """SELECT * FROM oauth_connections
           WHERE provider = 'google' AND provider_account_id = ?""",
        (subject,),
    )


def google_connection_for_user(user_id: str):
    return db.query_one(
        """SELECT * FROM oauth_connections
           WHERE user_id = ? AND provider = 'google' ORDER BY created_at ASC LIMIT 1""",
        (user_id,),
    )


def link_google_account(user_id: str, subject: str, email: str, name: str, avatar: str) -> None:
    now = db.utc_now()
    db.execute(
        """INSERT INTO oauth_connections
           (id, user_id, provider, provider_account_id, email, display_name, avatar_url,
            scopes, created_at, updated_at)
           VALUES (?, ?, 'google', ?, ?, ?, ?, 'openid email profile', ?, ?)""",
        (
            "oa_" + uuid.uuid4().hex,
            user_id,
            subject,
            normalize_email(email),
            (name or "")[:120],
            (avatar or "")[:500],
            now,
            now,
        ),
    )


def unlink_google_account(user_id: str) -> bool:
    cursor = db.execute(
        "DELETE FROM oauth_connections WHERE user_id = ? AND provider = 'google'",
        (user_id,),
    )
    return cursor.rowcount > 0


def login_required(view: Callable):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("user") is None:
            if request.method in {"GET", "HEAD"}:
                return redirect(url_for("auth.login", next=request.path))
            return current_app.response_class("Authentication required", status=401)
        return view(*args, **kwargs)

    return wrapped


def guest_only(view: Callable):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("user") is not None:
            return redirect(url_for("dashboard.overview"))
        return view(*args, **kwargs)

    return wrapped


def safe_next(target: str | None) -> str:
    if not target:
        return url_for("dashboard.overview")
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return url_for("dashboard.overview")
    if target.startswith("/app"):
        return target
    return url_for("dashboard.overview")


def init_app(app) -> None:
    app.before_request(load_session)
    app.before_request(load_login_challenge)

    @app.after_request
    def _cookie_cleanup(response):
        if g.get("auth_cookie_invalid"):
            clear_auth_cookie(response)
        if g.get("login_cookie_invalid"):
            clear_login_cookie(response)
        return response

    @app.context_processor
    def _inject_user():
        return {"current_user": g.get("user"), "auth_session": g.get("auth_session")}
