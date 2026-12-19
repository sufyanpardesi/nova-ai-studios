"""M1 WSGI entry point for Cloudflare Python Workers.

The existing Flask application is imported unchanged from ``nova``. Nothing in
this module writes to the project's real ``data/`` directory: inside a Worker
the data path is ephemeral, and M1 uses a file-backed SQLite database there
(not ``:memory:``, which cannot be shared across per-request connections).
No D1 binding is used and no secret value is stored on disk.

On Cloudflare, the ``workers`` module provides ``env`` and ``wsgi``. Locally
(offline, without Wrangler) the import falls back so the Flask app can still be
checked with the stdlib test client; ``Default`` is then ``None`` and must not
be treated as a successful Worker-runtime test.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from nova import create_app

try:  # Available only inside Cloudflare Python Workers.
    from workers import env, wsgi
except ImportError:  # pragma: no cover - local/offline compatibility checks
    env = None  # type: ignore[assignment]
    wsgi = None  # type: ignore[assignment]


_TRUE_VALUES = {"1", "true", "yes", "on"}


def _setting(name: str, default: str = "") -> str:
    """Read a Worker secret/var, falling back to os.environ for local checks."""
    if env is not None:
        value = getattr(env, name, "")
        if value:
            return str(value)
    return os.environ.get(name, default)


def build_worker_app(**overrides):
    """Create the Flask app with Worker-safe, non-persistent defaults."""
    secret = _setting("NOVA_SECRET_KEY", "")
    if len(secret) < 32:
        # M1 placeholder only: generated in memory, never written to any file.
        # Production must set the real value with `wrangler secret put`.
        secret = secrets.token_urlsafe(48)

    data_dir = _setting("NOVA_WORKER_DATA_DIR", "/tmp/nova-worker-m1")
    config = {
        "SECRET_KEY": secret,
        "DATA_DIR": data_dir,
        # A real file in the ephemeral Worker filesystem: every request opens
        # its own sqlite3 connection, so :memory: would not be shared.
        "DB_PATH": str(Path(data_dir) / "nova.db"),
        "PUBLIC_BASE_URL": _setting(
            "NOVA_PUBLIC_BASE_URL", "http://127.0.0.1:4000"
        ).rstrip("/"),
        "COOKIE_SECURE": _setting("NOVA_COOKIE_SECURE", "0").strip().lower()
        in _TRUE_VALUES,
        "TESTING": False,
    }
    config.update(overrides)
    return create_app(config)


# Build the app only inside a real Worker. Importing this module offline must
# not create directories or touch any filesystem path.
if wsgi is not None:
    app = build_worker_app()
    Default = wsgi.entrypoint(app)
else:  # pragma: no cover - offline-only sentinel
    app = None
    Default = None
