"""SQLite helpers, migrations and verified backups.

The database is local, uses WAL mode and enforces foreign keys on every
connection. There is no ORM and no network access.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from flask import current_app, g

SCHEMA_VERSION = 3
SCHEMA_FILE = Path(__file__).resolve().parent / "schema.sql"
BACKUP_KEEP = 20  # informational only: backups are never deleted automatically

# Phase 2 migration from schema v1. Every statement is additive: existing
# users, profiles, sessions and audit rows are preserved.
_V1_TO_V2 = (
    "ALTER TABLE users ADD COLUMN password_auth_enabled INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE users ADD COLUMN email_verified_at TEXT",
    "ALTER TABLE users ADD COLUMN totp_secret TEXT",
    "ALTER TABLE users ADD COLUMN totp_enabled INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE users ADD COLUMN totp_confirmed_at TEXT",
    "ALTER TABLE users ADD COLUMN totp_last_step INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE sessions ADD COLUMN auth_method TEXT NOT NULL DEFAULT 'password'",
    "ALTER TABLE oauth_connections ADD COLUMN email TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE oauth_connections ADD COLUMN display_name TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE oauth_connections ADD COLUMN avatar_url TEXT NOT NULL DEFAULT ''",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_provider_account
       ON oauth_connections (provider, provider_account_id)""",
    """CREATE TABLE IF NOT EXISTS email_tokens (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        purpose TEXT NOT NULL CHECK (purpose IN ('verify_email', 'reset_password')),
        token_hash TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_email_tokens_user ON email_tokens (user_id, purpose, created_at DESC)",
    """CREATE TABLE IF NOT EXISTS login_challenges (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        token_hash TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        consumed_at TEXT,
        ip_hash TEXT NOT NULL DEFAULT '',
        user_agent TEXT NOT NULL DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS idx_login_challenges_user ON login_challenges (user_id, consumed_at)",
    """CREATE TABLE IF NOT EXISTS recovery_codes (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        code_hash TEXT NOT NULL,
        created_at TEXT NOT NULL,
        used_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_recovery_codes_user ON recovery_codes (user_id, used_at)",
    """CREATE TABLE IF NOT EXISTS oauth_states (
        id TEXT PRIMARY KEY,
        state_hash TEXT NOT NULL UNIQUE,
        nonce TEXT NOT NULL,
        code_verifier TEXT NOT NULL,
        mode TEXT NOT NULL CHECK (mode IN ('login', 'link')),
        user_id TEXT REFERENCES users (id) ON DELETE CASCADE,
        next_path TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_oauth_states_expiry ON oauth_states (expires_at)",
    """CREATE TABLE IF NOT EXISTS rate_limit_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        scope TEXT NOT NULL,
        identity_hash TEXT NOT NULL,
        created_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_rate_limit_lookup ON rate_limit_events (scope, identity_hash, created_at)",
    "UPDATE users SET email_verified_at = updated_at WHERE email_verified = 1 AND email_verified_at IS NULL",
)


def _migrate_v2_to_v3(conn: sqlite3.Connection) -> None:
    """Additive Phase 3 migration.

    - Creates youtube_connect_states table.
    - Rebuilds oauth_connections to allow provider 'youtube' while preserving
      all existing rows and foreign-key references.
    """
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS youtube_connect_states (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
                state_hash TEXT NOT NULL UNIQUE,
                code_verifier TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_youtube_connect_states_user ON youtube_connect_states (user_id, used_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_youtube_connect_states_expiry ON youtube_connect_states (expires_at)"
        )

        # Rebuild oauth_connections to widen provider CHECK.
        conn.execute(
            """CREATE TABLE oauth_connections_new (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
                provider TEXT NOT NULL CHECK (provider IN ('google', 'youtube')),
                provider_account_id TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT '',
                display_name TEXT NOT NULL DEFAULT '',
                avatar_url TEXT NOT NULL DEFAULT '',
                access_token_encrypted TEXT,
                refresh_token_encrypted TEXT,
                scopes TEXT NOT NULL DEFAULT '',
                expires_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (user_id, provider, provider_account_id),
                UNIQUE (provider, provider_account_id)
            )"""
        )
        conn.execute(
            """INSERT INTO oauth_connections_new
               (id, user_id, provider, provider_account_id, email, display_name, avatar_url,
                access_token_encrypted, refresh_token_encrypted, scopes, expires_at, created_at, updated_at)
               SELECT id, user_id, provider, provider_account_id, email, display_name, avatar_url,
                access_token_encrypted, refresh_token_encrypted, scopes, expires_at, created_at, updated_at
               FROM oauth_connections"""
        )
        conn.execute("DROP TABLE oauth_connections")
        conn.execute("ALTER TABLE oauth_connections_new RENAME TO oauth_connections")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_oauth_user ON oauth_connections (user_id, provider)"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_provider_account ON oauth_connections (provider, provider_account_id)"
        )
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DB_PATH"])
    return g.db


def close_db(_exc=None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def query_one(sql: str, params: tuple = ()) -> sqlite3.Row | None:
    return get_db().execute(sql, params).fetchone()


def query_all(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    return get_db().execute(sql, params).fetchall()


def execute(sql: str, params: tuple = ()) -> sqlite3.Cursor:
    conn = get_db()
    cursor = conn.execute(sql, params)
    conn.commit()
    return cursor


def audit(user_id: str | None, event: str, detail: str = "", ip_hash: str = "") -> None:
    """Record a security-relevant event. Never pass secrets or tokens here."""

    execute(
        "INSERT INTO audit_log (user_id, event, detail, ip_hash, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, event, detail[:500], ip_hash[:64], utc_now()),
    )


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {row[0] for row in rows}


def backup_database(db_path: str | Path, backup_dir: str | Path, label: str = "manual") -> Path:
    """Create and verify a backup using SQLite's online backup API.

    Existing backups are never deleted or overwritten. A unique timestamp and
    suffix are added to the filename.
    """

    source_path = Path(db_path)
    if not source_path.exists():
        raise FileNotFoundError(f"database not found: {source_path}")

    target_dir = Path(backup_dir)
    target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_label = "".join(ch for ch in label if ch.isalnum() or ch in "-_")[:30] or "manual"
    target = target_dir / f"nova-{stamp}-{safe_label}.db"
    counter = 1
    while target.exists():
        target = target_dir / f"nova-{stamp}-{safe_label}-{counter}.db"
        counter += 1

    source = connect(source_path)
    destination = sqlite3.connect(str(target))
    try:
        source.backup(destination)
        destination.commit()
    finally:
        destination.close()
        source.close()
    os.chmod(target, 0o600)

    verify = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    try:
        integrity = verify.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"backup failed integrity check: {integrity}")
        tables = _table_names(verify)
        counts = {}
        for table in ("users", "sessions", "audit_log"):
            if table in tables:
                counts[table] = verify.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        verify.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    finally:
        verify.close()

    meta = {
        "source": str(source_path),
        "backup": str(target),
        "created_at": utc_now(),
        "integrity": "ok",
        "row_counts": counts,
    }
    target.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return target


def init_db(db_path: str | Path, backup_dir: str | Path | None = None) -> dict:
    """Create or upgrade the schema. Idempotent.

    A verified backup is taken before an existing populated database is
    upgraded. Fresh databases are simply initialized.
    """

    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    is_new = not path.exists() or path.stat().st_size == 0

    conn = connect(path)
    result: dict = {"created": False, "backup": None, "version": SCHEMA_VERSION}
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            result["version"] = version
            return result
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"database schema v{version} is newer than this build (v{SCHEMA_VERSION})"
            )

        populated = False
        if not is_new:
            populated = bool(_table_names(conn))
        if populated and backup_dir is not None:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.close()
            conn = None  # type: ignore[assignment]
            result["backup"] = str(
                backup_database(path, backup_dir, label=f"pre-migration-v{version}")
            )
            conn = connect(path)

        if version == 0:
            schema = SCHEMA_FILE.read_text(encoding="utf-8")
            conn.executescript(schema)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()
            version = SCHEMA_VERSION
        elif version == 1:
            try:
                conn.execute("BEGIN IMMEDIATE")
                for statement in _V1_TO_V2:
                    conn.execute(statement)
                conn.execute("PRAGMA user_version = 2")
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            # continue to v3
            version = 2

        if version == 2:
            _migrate_v2_to_v3(conn)
            version = 3

        if version != SCHEMA_VERSION:
            raise RuntimeError(f"no migration path from schema v{version}")

        result["created"] = is_new
        result["version"] = SCHEMA_VERSION
        return result
    finally:
        if conn is not None:
            conn.close()


def init_app(app) -> None:
    app.teardown_appcontext(close_db)
    backup_dir = Path(app.config["DATA_DIR"]) / "backups"
    info = init_db(app.config["DB_PATH"], backup_dir)
    app.extensions["nova_db_info"] = info


def user_is_empty(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def copy_file_atomic(source: Path, target: Path) -> None:
    """Small utility kept for future media handling; never used on uploads yet."""

    tmp = target.with_suffix(target.suffix + ".tmp")
    shutil.copy2(source, tmp)
    os.replace(tmp, target)
