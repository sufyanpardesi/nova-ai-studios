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

SCHEMA_VERSION = 7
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


# Phase 4-8 additions. Every change is additive: existing rows and foreign keys
# are preserved. Column additions are guarded so a partially applied migration
# can be resumed safely.
_V3_TO_V4_ADD_COLUMNS = (
    ("video_projects", "description", "ALTER TABLE video_projects ADD COLUMN description TEXT NOT NULL DEFAULT ''"),
    ("video_projects", "language", "ALTER TABLE video_projects ADD COLUMN language TEXT NOT NULL DEFAULT 'en'"),
    ("video_projects", "source_notes", "ALTER TABLE video_projects ADD COLUMN source_notes TEXT NOT NULL DEFAULT ''"),
    ("video_projects", "template_key", "ALTER TABLE video_projects ADD COLUMN template_key TEXT NOT NULL DEFAULT ''"),
    ("scripts", "scenes", "ALTER TABLE scripts ADD COLUMN scenes TEXT NOT NULL DEFAULT ''"),
    ("scripts", "narration", "ALTER TABLE scripts ADD COLUMN narration TEXT NOT NULL DEFAULT ''"),
    ("scripts", "storyboard", "ALTER TABLE scripts ADD COLUMN storyboard TEXT NOT NULL DEFAULT ''"),
    ("scripts", "subtitle_text", "ALTER TABLE scripts ADD COLUMN subtitle_text TEXT NOT NULL DEFAULT ''"),
    ("research_records", "category", "ALTER TABLE research_records ADD COLUMN category TEXT NOT NULL DEFAULT ''"),
    ("research_records", "language", "ALTER TABLE research_records ADD COLUMN language TEXT NOT NULL DEFAULT 'en'"),
    ("research_records", "summary", "ALTER TABLE research_records ADD COLUMN summary TEXT NOT NULL DEFAULT ''"),
    ("research_records", "relevance", "ALTER TABLE research_records ADD COLUMN relevance TEXT NOT NULL DEFAULT ''"),
    ("research_records", "source_verified", "ALTER TABLE research_records ADD COLUMN source_verified INTEGER NOT NULL DEFAULT 0 CHECK (source_verified IN (0, 1))"),
    ("research_records", "updated_at", "ALTER TABLE research_records ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''"),
    ("media_assets", "project_id", "ALTER TABLE media_assets ADD COLUMN project_id TEXT"),
    ("media_assets", "original_name", "ALTER TABLE media_assets ADD COLUMN original_name TEXT NOT NULL DEFAULT ''"),
    ("media_assets", "size_bytes", "ALTER TABLE media_assets ADD COLUMN size_bytes INTEGER NOT NULL DEFAULT 0"),
    ("media_assets", "checksum", "ALTER TABLE media_assets ADD COLUMN checksum TEXT NOT NULL DEFAULT ''"),
    ("media_assets", "privacy_status", "ALTER TABLE media_assets ADD COLUMN privacy_status TEXT NOT NULL DEFAULT 'private' CHECK (privacy_status = 'private')"),
    ("media_assets", "description", "ALTER TABLE media_assets ADD COLUMN description TEXT NOT NULL DEFAULT ''"),
)

_V3_TO_V4_TABLES = (
    """CREATE TABLE IF NOT EXISTS youtube_pending_selections (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        connection_id TEXT NOT NULL REFERENCES oauth_connections (id) ON DELETE CASCADE,
        candidates_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_youtube_pending_user ON youtube_pending_selections (user_id, used_at)",
    "CREATE INDEX IF NOT EXISTS idx_youtube_pending_expiry ON youtube_pending_selections (expires_at)",
    """CREATE TABLE IF NOT EXISTS channel_snapshots (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        channel_id TEXT NOT NULL,
        captured_at TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        thumbnail_url TEXT NOT NULL DEFAULT '',
        metrics_json TEXT NOT NULL DEFAULT '{}',
        source TEXT NOT NULL DEFAULT 'youtube_data_api',
        FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE
    )""",
    "CREATE INDEX IF NOT EXISTS idx_channel_snapshots_user ON channel_snapshots (user_id, channel_id, captured_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_scripts_user ON scripts (user_id, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_research_user_topic ON research_records (user_id, topic)",
    "CREATE INDEX IF NOT EXISTS idx_media_user_kind ON media_assets (user_id, kind, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_uploads_user ON uploads (user_id, status, created_at DESC)",
)


def _migrate_v3_to_v4(conn: sqlite3.Connection) -> None:
    """Additive Phase 4-8 migration, wrapped in one transaction."""

    try:
        conn.execute("BEGIN IMMEDIATE")
        existing_tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table, column, ddl in _V3_TO_V4_ADD_COLUMNS:
            if table not in existing_tables:
                continue
            existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                conn.execute(ddl)
        for ddl in _V3_TO_V4_TABLES:
            upper = ddl.upper().strip()
            if upper.startswith("CREATE INDEX"):
                # Skip index creation if the target table does not exist (defensive).
                parts = upper.split(" ON ", 1)
                if len(parts) == 2:
                    table_name = parts[1].split("(", 1)[0].strip().strip('"').strip("'")
                    if table_name.lower() not in {t.lower() for t in existing_tables}:
                        continue
            conn.execute(ddl)
            if upper.startswith("CREATE TABLE"):
                # Refresh table set so following indexes can be created.
                existing_tables = {
                    row[0]
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
        conn.execute("PRAGMA user_version = 4")
        conn.commit()
    except Exception:
        conn.rollback()
        raise



# Phase 6-9 additions (additive).
_V5_TO_V6_ADD_COLUMNS = (
    ("render_jobs", "output_path", "ALTER TABLE render_jobs ADD COLUMN output_path TEXT NOT NULL DEFAULT ''"),
    ("render_jobs", "progress", "ALTER TABLE render_jobs ADD COLUMN progress INTEGER NOT NULL DEFAULT 0"),
    ("render_jobs", "output_asset_id", "ALTER TABLE render_jobs ADD COLUMN output_asset_id TEXT"),
    ("render_jobs", "config_json", "ALTER TABLE render_jobs ADD COLUMN config_json TEXT NOT NULL DEFAULT '{}'"),
)

_V5_TO_V6_TABLES = (
    """CREATE TABLE IF NOT EXISTS assistant_conversations (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        title TEXT NOT NULL DEFAULT 'New conversation',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (id, user_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_assistant_conv_user ON assistant_conversations (user_id, updated_at DESC)",
    """CREATE TABLE IF NOT EXISTS assistant_messages (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('user','assistant','system')),
        content TEXT NOT NULL DEFAULT '',
        provider TEXT NOT NULL DEFAULT 'local',
        created_at TEXT NOT NULL,
        FOREIGN KEY (conversation_id, user_id) REFERENCES assistant_conversations (id, user_id) ON DELETE CASCADE
    )""",
    "CREATE INDEX IF NOT EXISTS idx_assistant_msg_conv ON assistant_messages (conversation_id, user_id, created_at)",
)


def _migrate_v5_to_v6(conn):
    """Additive Phase 6-9 migration (render metadata + assistant history)."""
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing_tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, column, ddl in _V5_TO_V6_ADD_COLUMNS:
            if table not in existing_tables:
                continue
            existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                conn.execute(ddl)
        for ddl in _V5_TO_V6_TABLES:
            conn.execute(ddl)
        conn.execute("PRAGMA user_version = 6")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


_V6_TO_V7_ADD_COLUMNS = (
    ("schedules", "title", "ALTER TABLE schedules ADD COLUMN title TEXT NOT NULL DEFAULT ''"),
    ("schedules", "notes", "ALTER TABLE schedules ADD COLUMN notes TEXT NOT NULL DEFAULT ''"),
    ("schedules", "timezone", "ALTER TABLE schedules ADD COLUMN timezone TEXT NOT NULL DEFAULT 'UTC'"),
    ("schedules", "updated_at", "ALTER TABLE schedules ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''"),
    ("uploads", "title", "ALTER TABLE uploads ADD COLUMN title TEXT NOT NULL DEFAULT ''"),
    ("uploads", "description", "ALTER TABLE uploads ADD COLUMN description TEXT NOT NULL DEFAULT ''"),
    ("uploads", "tags", "ALTER TABLE uploads ADD COLUMN tags TEXT NOT NULL DEFAULT ''"),
    ("uploads", "destination", "ALTER TABLE uploads ADD COLUMN destination TEXT NOT NULL DEFAULT ''"),
    ("uploads", "scheduled_for", "ALTER TABLE uploads ADD COLUMN scheduled_for TEXT"),
    ("uploads", "updated_at", "ALTER TABLE uploads ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''"),
)

_V6_TO_V7_TABLES = (
    # Ensure Phase 8 tables exist even on older DBs that never created them.
    """CREATE TABLE IF NOT EXISTS schedules (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        channel_id TEXT,
        video_project_id TEXT,
        title TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        timezone TEXT NOT NULL DEFAULT 'UTC',
        scheduled_for TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'cancelled', 'done')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL DEFAULT '',
        FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE,
        FOREIGN KEY (video_project_id, user_id) REFERENCES video_projects (id, user_id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS uploads (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        channel_id TEXT,
        video_project_id TEXT,
        title TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        tags TEXT NOT NULL DEFAULT '',
        destination TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'uploading', 'uploaded', 'failed', 'cancelled')),
        privacy_status TEXT NOT NULL DEFAULT 'private' CHECK (privacy_status = 'private'),
        youtube_video_id TEXT,
        error_message TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        uploaded_at TEXT,
        scheduled_for TEXT,
        updated_at TEXT NOT NULL DEFAULT '',
        FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE,
        FOREIGN KEY (video_project_id, user_id) REFERENCES video_projects (id, user_id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS project_reviews (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        video_project_id TEXT NOT NULL,
        previous_status TEXT NOT NULL DEFAULT '',
        new_status TEXT NOT NULL DEFAULT '',
        comment TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        FOREIGN KEY (video_project_id, user_id) REFERENCES video_projects (id, user_id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS upload_jobs (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        upload_id TEXT NOT NULL REFERENCES uploads (id) ON DELETE CASCADE,
        action TEXT NOT NULL DEFAULT 'queued',
        status TEXT NOT NULL DEFAULT 'queued',
        detail TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )""",
)


def _migrate_v6_to_v7(conn):
    """Additive Phase 8 completion migration (calendar/review/upload manager/history/analytics support)."""
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing_tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # Rebuild schedules/uploads to allow nullable channel_id while preserving data.
        for table_name, create_sql, copy_sql in (
            (
                "schedules",
                """CREATE TABLE schedules_new (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
                    channel_id TEXT,
                    video_project_id TEXT,
                    title TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    timezone TEXT NOT NULL DEFAULT 'UTC',
                    scheduled_for TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'cancelled', 'done')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE,
                    FOREIGN KEY (video_project_id, user_id) REFERENCES video_projects (id, user_id) ON DELETE CASCADE
                )""",
                """INSERT INTO schedules_new (id,user_id,channel_id,video_project_id,title,notes,timezone,scheduled_for,status,created_at,updated_at)
                   SELECT id,user_id,channel_id,video_project_id,
                          COALESCE(title,''), COALESCE(notes,''), COALESCE(timezone,'UTC'),
                          scheduled_for,status,created_at, COALESCE(updated_at, created_at)
                   FROM schedules""",
            ),
            (
                "uploads",
                """CREATE TABLE uploads_new (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
                    channel_id TEXT,
                    video_project_id TEXT,
                    title TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    tags TEXT NOT NULL DEFAULT '',
                    destination TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'uploading', 'uploaded', 'failed', 'cancelled')),
                    privacy_status TEXT NOT NULL DEFAULT 'private' CHECK (privacy_status = 'private'),
                    youtube_video_id TEXT,
                    error_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    uploaded_at TEXT,
                    scheduled_for TEXT,
                    updated_at TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE,
                    FOREIGN KEY (video_project_id, user_id) REFERENCES video_projects (id, user_id) ON DELETE CASCADE
                )""",
                """INSERT INTO uploads_new (id,user_id,channel_id,video_project_id,title,description,tags,destination,status,privacy_status,youtube_video_id,error_message,created_at,uploaded_at,scheduled_for,updated_at)
                   SELECT id,user_id,channel_id,video_project_id,
                          COALESCE(title,''), COALESCE(description,''), COALESCE(tags,''), COALESCE(destination,''),
                          status,privacy_status,youtube_video_id,error_message,created_at,uploaded_at,
                          COALESCE(scheduled_for,NULL), COALESCE(updated_at, created_at)
                   FROM uploads""",
            ),
        ):
            if table_name not in existing_tables:
                continue
            cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table_name})")}
            # Only rebuild if we need to relax channel_id nullability or add missing columns.
            needs_rebuild = ("title" not in cols) or ("updated_at" not in cols) or (table_name == "uploads" and "destination" not in cols) or True
            if needs_rebuild:
                conn.execute("PRAGMA foreign_keys = OFF")
                conn.execute(create_sql)
                # Build copy SQL dynamically for existing columns.
                old_cols = cols
                if table_name == "schedules":
                    select_parts = [
                        "id","user_id","channel_id","video_project_id",
                        "COALESCE(title,'')" if "title" in old_cols else "''",
                        "COALESCE(notes,'')" if "notes" in old_cols else "''",
                        "COALESCE(timezone,'UTC')" if "timezone" in old_cols else "'UTC'",
                        "scheduled_for","status","created_at",
                        "COALESCE(updated_at, created_at)" if "updated_at" in old_cols else "created_at",
                    ]
                    conn.execute("INSERT INTO schedules_new (id,user_id,channel_id,video_project_id,title,notes,timezone,scheduled_for,status,created_at,updated_at) SELECT " + ",".join(select_parts) + " FROM schedules")
                else:
                    select_parts = [
                        "id","user_id","channel_id","video_project_id",
                        "COALESCE(title,'')" if "title" in old_cols else "''",
                        "COALESCE(description,'')" if "description" in old_cols else "''",
                        "COALESCE(tags,'')" if "tags" in old_cols else "''",
                        "COALESCE(destination,'')" if "destination" in old_cols else "''",
                        "status","privacy_status","youtube_video_id","error_message","created_at","uploaded_at",
                        "COALESCE(scheduled_for,NULL)" if "scheduled_for" in old_cols else "NULL",
                        "COALESCE(updated_at, created_at)" if "updated_at" in old_cols else "created_at",
                    ]
                    conn.execute("INSERT INTO uploads_new (id,user_id,channel_id,video_project_id,title,description,tags,destination,status,privacy_status,youtube_video_id,error_message,created_at,uploaded_at,scheduled_for,updated_at) SELECT " + ",".join(select_parts) + " FROM uploads")
                conn.execute(f"DROP TABLE {table_name}")
                conn.execute(f"ALTER TABLE {table_name}_new RENAME TO {table_name}")
                conn.execute("PRAGMA foreign_keys = ON")
                existing_tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

        # Ensure columns exist for DBs that somehow missed rebuild.
        existing_tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, column, ddl in _V6_TO_V7_ADD_COLUMNS:
            if table not in existing_tables:
                continue
            existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                conn.execute(ddl)
        for ddl in _V6_TO_V7_TABLES:
            conn.execute(ddl)
        # Indexes (idempotent)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_schedules_user_time ON schedules (user_id, scheduled_for)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_uploads_user ON uploads (user_id, status, created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_project_reviews_project ON project_reviews (user_id, video_project_id, created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_upload_jobs_upload ON upload_jobs (user_id, upload_id, created_at DESC)")
        conn.execute("PRAGMA user_version = 7")
        conn.commit()
    except Exception:
        conn.rollback()
        raise

# Phase 5 (Channel Intelligence): saved authorized video metadata.
_V4_TO_V5_TABLES = (
    """CREATE TABLE IF NOT EXISTS channel_videos (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        channel_id TEXT NOT NULL,
        video_id TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        published_at TEXT NOT NULL DEFAULT '',
        thumbnail_url TEXT NOT NULL DEFAULT '',
        view_count TEXT NOT NULL DEFAULT '',
        like_count TEXT NOT NULL DEFAULT '',
        comment_count TEXT NOT NULL DEFAULT '',
        captured_at TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT 'youtube_data_api',
        FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE,
        UNIQUE (user_id, channel_id, video_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_channel_videos_user ON channel_videos (user_id, channel_id, published_at DESC)",
)


def _migrate_v4_to_v5(conn: sqlite3.Connection) -> None:
    """Additive Phase 5 migration for saved video metadata."""

    try:
        conn.execute("BEGIN IMMEDIATE")
        for ddl in _V4_TO_V5_TABLES:
            conn.execute(ddl)
        conn.execute("PRAGMA user_version = 5")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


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


def verify_backup(backup_path: str | Path) -> dict:
    """Validate a backup without changing anything. Returns integrity metadata."""

    path = Path(backup_path)
    if not path.exists():
        raise FileNotFoundError(f"backup not found: {path}")
    verify = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        integrity = verify.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"backup failed integrity check: {integrity}")
        version = int(verify.execute("PRAGMA user_version").fetchone()[0])
        tables = _table_names(verify)
        counts = {}
        for table in ("users", "sessions", "audit_log"):
            if table in tables:
                counts[table] = verify.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        return {
            "backup": str(path),
            "integrity": integrity,
            "schema_version": version,
            "row_counts": counts,
            "tables": len(tables),
        }
    finally:
        verify.close()


def restore_database(
    backup_path: str | Path,
    db_path: str | Path,
    backup_dir: str | Path,
    dry_run: bool = False,
    confirmed: bool = False,
) -> dict:
    """Restore from a verified backup. Never automatic or silent.

    A new verified safety backup of the current database is created first.
    The source is opened read-only and SQLite's online backup API writes into
    the current database, which keeps WAL handling correct. Explicit
    ``confirmed=True`` is required for a real restore.
    """

    info = verify_backup(backup_path)
    if info["schema_version"] > SCHEMA_VERSION:
        raise RuntimeError(
            f"backup schema v{info['schema_version']} is newer than this build (v{SCHEMA_VERSION})"
        )
    if dry_run:
        return {"dry_run": True, **info, "safety_backup": None}

    if not confirmed:
        raise RuntimeError("restore requires explicit confirmation (confirmed=True)")

    target = Path(db_path)
    safety_backup = None
    if target.exists() and target.stat().st_size > 0:
        safety_backup = str(backup_database(target, backup_dir, label="pre-restore"))

    source = sqlite3.connect(f"file:{Path(backup_path)}?mode=ro", uri=True)
    destination = sqlite3.connect(str(target), timeout=10.0)
    try:
        source.backup(destination)
        destination.commit()
        destination.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        destination.close()
        source.close()

    after = verify_backup(target)
    if after["integrity"] != "ok":
        raise RuntimeError("restored database failed integrity check")
    return {"dry_run": False, **info, "safety_backup": safety_backup, "restored": str(target)}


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

        if version == 3:
            _migrate_v3_to_v4(conn)
            version = 4

        if version == 4:
            _migrate_v4_to_v5(conn)
            version = 5

        if version == 5:
            _migrate_v5_to_v6(conn)
            version = 6

        if version == 6:
            _migrate_v6_to_v7(conn)
            version = 7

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
