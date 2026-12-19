"""Configuration for NOVA AI Studios.

Only free, local defaults are used. Every integration that needs external
credentials stays disabled until the owner explicitly configures it.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = BASE_DIR / "data"

APP_NAME = "NOVA AI Studios"
APP_TAGLINE = "One Platform. Multiple Studios. Unlimited Creativity."
# One consistent versioning policy: APP_VERSION is the single source of truth
# for the package version, health check, CLI banner and User-Agent strings.
APP_VERSION = "0.6.0"  # pre-production: live OAuth/SMTP/Worker/external AI unverified; phases 6-9 local workflows implemented
PHASE = 9


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _load_or_create_secret(data_dir: Path) -> str:
    """Return the signing key, creating a private file on first run.

    A file keeps sessions valid across restarts without asking the owner to
    invent a secret. It is never committed (data/ is git-ignored).
    """

    env_secret = os.environ.get("NOVA_SECRET_KEY", "").strip()
    if len(env_secret) >= 32:
        return env_secret

    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    key_file = data_dir / "secret_key"
    if key_file.exists():
        stored = key_file.read_text(encoding="utf-8").strip()
        if len(stored) >= 32:
            return stored

    generated = secrets.token_urlsafe(48)
    key_file.write_text(generated, encoding="utf-8")
    os.chmod(key_file, 0o600)
    return generated


def build_config(overrides: dict | None = None) -> dict:
    overrides = dict(overrides or {})
    data_dir = Path(
        overrides.get("DATA_DIR")
        or os.environ.get("NOVA_DATA_DIR")
        or DEFAULT_DATA_DIR
    ).expanduser().resolve()

    db_path = Path(
        overrides.get("DB_PATH")
        or os.environ.get("NOVA_DB_PATH")
        or (data_dir / "nova.db")
    ).expanduser().resolve()

    secret_key = overrides.get("SECRET_KEY") or _load_or_create_secret(data_dir)

    config = {
        "APP_NAME": APP_NAME,
        "APP_TAGLINE": APP_TAGLINE,
        "APP_VERSION": APP_VERSION,
        "PHASE": PHASE,
        "DATA_DIR": str(data_dir),
        "DB_PATH": str(db_path),
        "SECRET_KEY": secret_key,
        "TESTING": _env_bool("NOVA_TESTING"),
        "DEBUG": _env_bool("NOVA_DEBUG"),
        "COOKIE_SECURE": _env_bool("NOVA_COOKIE_SECURE"),
        "PUBLIC_BASE_URL": os.environ.get("NOVA_PUBLIC_BASE_URL", "http://127.0.0.1:4000").rstrip("/"),
        "AUTH_COOKIE_NAME": "nova_session",
        "LOGIN_COOKIE_NAME": "nova_login",
        "SESSION_COOKIE_NAME": "nova_flash",
        "SESSION_TTL_SECONDS": 14 * 24 * 60 * 60,
        "SESSION_IDLE_SECONDS": 7 * 24 * 60 * 60,
        "LOGIN_CHALLENGE_TTL_SECONDS": 10 * 60,
        "EMAIL_VERIFY_TTL_SECONDS": 24 * 60 * 60,
        "PASSWORD_RESET_TTL_SECONDS": 30 * 60,
        "OAUTH_STATE_TTL_SECONDS": 10 * 60,
        "MAX_CONTENT_LENGTH": 10 * 1024 * 1024,  # forms/uploads capped; per-file checks also enforced
        # Phase 8 asset uploads: local, private-by-default storage.
        "MAX_UPLOAD_BYTES": int(os.environ.get("NOVA_MAX_UPLOAD_BYTES", "8") or 8) * 1024 * 1024,
        "UPLOAD_DIR_NAME": "uploads",
        "ALLOWED_UPLOAD_MIME": (
            "image/png", "image/jpeg", "image/gif", "image/webp",
            "audio/mpeg", "audio/mp4", "audio/ogg", "audio/wav",
            "video/mp4", "video/webm", "video/quicktime",
            "application/pdf", "text/plain",
        ),
        "RATE_LIMIT_BACKEND": "database",
        "RATE_LIMITS": {
            "login": {"limit": 10, "window": 15 * 60},
            "register": {"limit": 5, "window": 60 * 60},
            "password": {"limit": 5, "window": 15 * 60},
            "delete": {"limit": 3, "window": 60 * 60},
            "email": {"limit": 5, "window": 60 * 60},
            "reset": {"limit": 5, "window": 60 * 60},
            "oauth": {"limit": 20, "window": 15 * 60},
            "totp": {"limit": 8, "window": 15 * 60},
            "project": {"limit": 40, "window": 15 * 60},
            "research": {"limit": 40, "window": 15 * 60},
            "asset": {"limit": 30, "window": 15 * 60},
            "assistant": {"limit": 30, "window": 15 * 60},
            "default": {"limit": 60, "window": 60},
        },
        # External integrations: intentionally empty by default. Presence of a
        # client id does not activate Google sign-in; NOVA_GOOGLE_OAUTH_ENABLED
        # must also be set to an explicit true value.
        "GOOGLE_CLIENT_ID": os.environ.get("NOVA_GOOGLE_CLIENT_ID", "").strip(),
        "GOOGLE_CLIENT_SECRET": os.environ.get("NOVA_GOOGLE_CLIENT_SECRET", "").strip(),
        "GOOGLE_REDIRECT_URI": os.environ.get("NOVA_GOOGLE_REDIRECT_URI", "").strip(),
        "GOOGLE_OAUTH_ENABLED": _env_bool("NOVA_GOOGLE_OAUTH_ENABLED"),
        "GOOGLE_ISSUERS": ("https://accounts.google.com", "accounts.google.com"),
        "GOOGLE_AUTH_ENDPOINT": "https://accounts.google.com/o/oauth2/v2/auth",
        "GOOGLE_TOKEN_ENDPOINT": "https://oauth2.googleapis.com/token",
        "GOOGLE_JWKS_ENDPOINT": "https://www.googleapis.com/oauth2/v3/certs",
        # Provider-independent email. "outbox" is a local development adapter;
        # "smtp" uses configured SMTP (Gmail supported). Missing SMTP config falls
        # back to local outbox; failed SMTP is preserved to outbox but not marked delivered.
        "EMAIL_BACKEND": (os.environ.get("EMAIL_BACKEND") or os.environ.get("NOVA_EMAIL_BACKEND") or "outbox").strip().lower(),
        "MAIL_FROM_NAME": (os.environ.get("MAIL_FROM_NAME") or "NOVA AI Studios").strip(),
        "MAIL_FROM_ADDRESS": (os.environ.get("MAIL_FROM_ADDRESS") or os.environ.get("NOVA_EMAIL_FROM_ADDRESS") or "").strip(),
        "EMAIL_FROM": (os.environ.get("MAIL_FROM_ADDRESS") or os.environ.get("NOVA_EMAIL_FROM") or "NOVA AI Studios <no-reply@localhost>").strip(),
        "SMTP_HOST": (os.environ.get("SMTP_HOST") or os.environ.get("NOVA_SMTP_HOST") or "").strip(),
        "SMTP_PORT": int((os.environ.get("SMTP_PORT") or os.environ.get("NOVA_SMTP_PORT") or "587") or 587),
        "SMTP_USERNAME": (os.environ.get("SMTP_USERNAME") or os.environ.get("NOVA_SMTP_USERNAME") or "").strip(),
        "SMTP_APP_PASSWORD": (os.environ.get("SMTP_APP_PASSWORD") or os.environ.get("SMTP_PASSWORD") or os.environ.get("NOVA_SMTP_PASSWORD") or ""),
        "SMTP_PASSWORD": (os.environ.get("SMTP_APP_PASSWORD") or os.environ.get("SMTP_PASSWORD") or os.environ.get("NOVA_SMTP_PASSWORD") or ""),
        "SMTP_USE_TLS": _env_bool("SMTP_USE_TLS", _env_bool("NOVA_SMTP_USE_TLS", True)),
        "SMTP_TIMEOUT": int((os.environ.get("SMTP_TIMEOUT") or os.environ.get("NOVA_SMTP_TIMEOUT") or "15") or 15),
        # YouTube channel OAuth (Phase 3). Separate from Google sign-in.
        # Read-only scope only; no upload/publish/manage actions.
        "YOUTUBE_CLIENT_ID": (os.environ.get("NOVA_YOUTUBE_CLIENT_ID") or os.environ.get("NOVA_GOOGLE_CLIENT_ID") or "").strip(),
        "YOUTUBE_CLIENT_SECRET": (os.environ.get("NOVA_YOUTUBE_CLIENT_SECRET") or os.environ.get("NOVA_GOOGLE_CLIENT_SECRET") or "").strip(),
        "YOUTUBE_REDIRECT_URI": (os.environ.get("NOVA_YOUTUBE_REDIRECT_URI") or "").strip(),
        "YOUTUBE_OAUTH_ENABLED": _env_bool("NOVA_YOUTUBE_OAUTH_ENABLED"),
        "YOUTUBE_SCOPES": ("https://www.googleapis.com/auth/youtube.readonly",),
        "YOUTUBE_AUTH_ENDPOINT": "https://accounts.google.com/o/oauth2/v2/auth",
        "YOUTUBE_TOKEN_ENDPOINT": "https://oauth2.googleapis.com/token",
        "YOUTUBE_REVOKE_ENDPOINT": "https://oauth2.googleapis.com/revoke",
        "YOUTUBE_API_BASE": "https://www.googleapis.com/youtube/v3",
        "YOUTUBE_CONNECT_STATE_TTL_SECONDS": 10 * 60,
        "YOUTUBE_SELECTION_TTL_SECONDS": 10 * 60,
        # Dedicated token encryption key (32-byte urlsafe base64 or hex). Required
        # for secure YouTube token persistence. Missing/invalid => persistence disabled.
        "TOKEN_ENCRYPTION_KEY": (os.environ.get("NOVA_TOKEN_ENCRYPTION_KEY") or "").strip(),
        "YOUTUBE_ENABLED": False,
        "AI_PROVIDERS_ENABLED": False,
    }
    config.update(overrides)

    # Testing helpers may disable throttling explicitly.
    if config.get("TESTING"):
        config.setdefault("SESSION_COOKIE_SECURE", False)
    return config
