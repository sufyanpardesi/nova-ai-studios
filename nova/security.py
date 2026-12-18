"""Security primitives: CSRF, rate limiting, headers and request identity."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

from flask import abort, current_app, g, request, session

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class RateLimited(Exception):
    def __init__(self, retry_after: int):
        super().__init__("too many requests")
        self.retry_after = max(1, int(retry_after))


class _MemoryBackend:
    """Process-local fallback. Correct only for a single process."""

    def __init__(self, limits: dict):
        self.limits = limits
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, scope: str, identity: str) -> None:
        rule = self.limits.get(scope) or self.limits.get("default") or {
            "limit": 60,
            "window": 60,
        }
        limit = int(rule["limit"])
        window = int(rule["window"])
        now = time.monotonic()
        key = f"{scope}|{identity}"
        with self._lock:
            bucket = self._hits[key]
            cutoff = now - window
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = window - (now - bucket[0]) if bucket else window
                raise RateLimited(retry_after)
            bucket.append(now)
            if len(self._hits) > 20000:
                for stale in [k for k, v in self._hits.items() if not v or v[-1] < cutoff]:
                    self._hits.pop(stale, None)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


class _DatabaseBackend:
    """Shared sliding-window limiter stored in SQLite.

    This works for every process that shares the database, unlike the memory
    backend. It stores only a keyed identity hash, never an email or raw IP.
    """

    def __init__(self, limits: dict):
        self.limits = limits

    def _key(self, scope: str, identity: str) -> str:
        secret = current_app.config["SECRET_KEY"].encode("utf-8")
        return hmac.new(
            secret, f"{scope}|{identity}".encode("utf-8"), hashlib.sha256
        ).hexdigest()

    def hit(self, scope: str, identity: str) -> None:
        import sqlite3

        rule = self.limits.get(scope) or self.limits.get("default") or {
            "limit": 60,
            "window": 60,
        }
        limit = int(rule["limit"])
        window = int(rule["window"])
        now = time.time()
        cutoff = now - window
        key = self._key(scope, identity)
        connection = sqlite3.connect(
            current_app.config["DB_PATH"], timeout=10.0
        )
        try:
            connection.execute("PRAGMA busy_timeout = 5000")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "DELETE FROM rate_limit_events WHERE scope = ? AND identity_hash = ? AND created_at < ?",
                (scope, key, cutoff),
            )
            row = connection.execute(
                "SELECT COUNT(*) AS c, MIN(created_at) AS oldest FROM rate_limit_events "
                "WHERE scope = ? AND identity_hash = ?",
                (scope, key),
            ).fetchone()
            count = row[0] if row else 0
            if count >= limit:
                oldest = row[1] if row and row[1] is not None else now
                connection.rollback()
                raise RateLimited(max(1, int(window - (now - oldest)) + 1))
            connection.execute(
                "INSERT INTO rate_limit_events (scope, identity_hash, created_at) VALUES (?, ?, ?)",
                (scope, key, now),
            )
            if secrets.randbelow(200) == 0:
                connection.execute(
                    "DELETE FROM rate_limit_events WHERE created_at < ?", (now - 86400,)
                )
            connection.commit()
        except RateLimited:
            raise
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def reset(self) -> None:
        import sqlite3

        connection = sqlite3.connect(current_app.config["DB_PATH"], timeout=10.0)
        try:
            connection.execute("DELETE FROM rate_limit_events")
            connection.commit()
        finally:
            connection.close()


class RateLimiter:
    """Facade over a shared or process-local backend."""

    def __init__(self, limits: dict, backend: str = "database"):
        self.backend_name = "memory" if backend == "memory" else "database"
        self._backend = (
            _MemoryBackend(limits) if self.backend_name == "memory" else _DatabaseBackend(limits)
        )

    def hit(self, scope: str, identity: str) -> None:
        self._backend.hit(scope, identity)

    def reset(self) -> None:
        self._backend.reset()


def init_rate_limiter(app) -> None:
    app.extensions["nova_limiter"] = RateLimiter(
        app.config["RATE_LIMITS"], backend=app.config.get("RATE_LIMIT_BACKEND", "database")
    )


def limiter() -> RateLimiter:
    return current_app.extensions["nova_limiter"]


def client_ip() -> str:
    # Deliberately ignores X-Forwarded-For: a public deployment must configure
    # a trusted proxy in front of the app first (see SECURITY.md).
    return request.remote_addr or "unknown"


def ip_hash(ip: str | None = None) -> str:
    secret = current_app.config["SECRET_KEY"].encode("utf-8")
    value = (ip or client_ip()).encode("utf-8")
    return hmac.new(secret, value, hashlib.sha256).hexdigest()[:24]


def csrf_token() -> str:
    token = session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf"] = token
    return token


def rotate_csrf() -> None:
    session["csrf"] = secrets.token_urlsafe(32)


def _same_origin() -> bool:
    fetch_site = request.headers.get("Sec-Fetch-Site", "")
    if fetch_site == "cross-site":
        return False
    origin = request.headers.get("Origin")
    if origin:
        parsed = urlsplit(origin)
        return bool(parsed.netloc) and parsed.netloc.lower() == request.host.lower()
    return True


def init_csrf(app) -> None:
    @app.before_request
    def _csrf_guard():
        if request.method in SAFE_METHODS:
            return None
        if request.endpoint == "static":
            return None
        supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
        expected = session.get("csrf", "")
        if not _same_origin():
            current_app.logger.warning("csrf: rejected cross-origin request to %s", request.path)
            abort(403)
        if not expected or not supplied or not hmac.compare_digest(str(expected), str(supplied)):
            current_app.logger.warning("csrf: rejected request to %s", request.path)
            abort(403)
        return None


def security_headers(response):
    app = current_app
    secure = bool(app.config.get("COOKIE_SECURE"))
    csp = (
        "default-src 'self'; "
        "base-uri 'none'; "
        "object-src 'none'; "
        "frame-ancestors 'none'; "
        "form-action 'self'; "
        "img-src 'self' data:; "
        "font-src 'self'; "
        "style-src 'self'; "
        "script-src 'self'; "
        "connect-src 'self'; "
        "manifest-src 'self'"
    )
    if secure:
        csp += "; upgrade-insecure-requests"
    response.headers.setdefault("Content-Security-Policy", csp)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    )
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    if secure:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )

    path = request.path
    if path.startswith("/app") or path.startswith("/auth"):
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["Pragma"] = "no-cache"
    elif response.mimetype == "text/html":
        response.headers.setdefault("Cache-Control", "no-cache")
    else:
        response.headers.setdefault("Cache-Control", "public, max-age=3600")
    return response


def init_app(app) -> None:
    init_rate_limiter(app)
    init_csrf(app)

    @app.after_request
    def _headers(response):
        return security_headers(response)
