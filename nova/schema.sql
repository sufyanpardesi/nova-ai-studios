-- NOVA AI Studios - schema version 3 (Phase 3 YouTube channel connection)
--
-- Ownership rules:
--   * Every user-owned row carries user_id NOT NULL with ON DELETE CASCADE.
--   * Child tables reference (parent_id, user_id) so the database itself
--     rejects a row that mixes two owners.
--   * YouTube uploads are database-constrained to privacy_status = 'private'.
--
-- Phase 2 additions: email verification and password-reset tokens, TOTP 2FA,
-- recovery codes, pending login challenges, OAuth state/nonce/PKCE records and
-- a database-backed rate-limit event table.
-- Phase 3 additions: YouTube connect state table and widened OAuth provider support.

CREATE TABLE users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    password_auth_enabled INTEGER NOT NULL DEFAULT 1,
    email_verified INTEGER NOT NULL DEFAULT 0 CHECK (email_verified IN (0, 1)),
    email_verified_at TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'deleted')),
    password_changed_at TEXT NOT NULL,
    totp_secret TEXT,
    totp_enabled INTEGER NOT NULL DEFAULT 0,
    totp_confirmed_at TEXT,
    totp_last_step INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE profiles (
    user_id TEXT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    display_name TEXT NOT NULL,
    bio TEXT NOT NULL DEFAULT '',
    locale TEXT NOT NULL DEFAULT 'en' CHECK (locale IN ('en', 'ur', 'ar')),
    timezone TEXT NOT NULL DEFAULT 'UTC',
    updated_at TEXT NOT NULL
);

CREATE TABLE user_settings (
    user_id TEXT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    theme TEXT NOT NULL DEFAULT 'dark' CHECK (theme IN ('dark')),
    email_notifications INTEGER NOT NULL DEFAULT 0 CHECK (email_notifications IN (0, 1)),
    default_upload_privacy TEXT NOT NULL DEFAULT 'private' CHECK (default_upload_privacy = 'private'),
    updated_at TEXT NOT NULL
);

CREATE TABLE sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    auth_method TEXT NOT NULL DEFAULT 'password',
    ip_hash TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_sessions_user ON sessions (user_id, revoked_at);

CREATE TABLE oauth_connections (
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
);
CREATE INDEX idx_oauth_user ON oauth_connections (user_id, provider);

CREATE TABLE studios (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    tagline TEXT NOT NULL,
    phase INTEGER NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE channels (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    oauth_connection_id TEXT REFERENCES oauth_connections (id) ON DELETE SET NULL,
    platform TEXT NOT NULL DEFAULT 'youtube' CHECK (platform = 'youtube'),
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    handle TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    thumbnail_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'connected' CHECK (status IN ('connected', 'revoked', 'error')),
    connected_at TEXT NOT NULL,
    last_synced_at TEXT,
    UNIQUE (id, user_id),
    UNIQUE (user_id, platform, external_id)
);

CREATE TABLE channel_preferences (
    channel_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    niche TEXT NOT NULL DEFAULT '',
    audience TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'en',
    upload_schedule TEXT NOT NULL DEFAULT '',
    branding_notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE
);

CREATE TABLE content_strategies (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    channel_id TEXT,
    studio_id TEXT REFERENCES studios (id) ON DELETE SET NULL,
    niche TEXT NOT NULL DEFAULT '',
    audience TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'en',
    cadence TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE
);

CREATE TABLE research_records (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    channel_id TEXT,
    topic TEXT NOT NULL,
    source_name TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    retrieved_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE
);

CREATE TABLE scripts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    channel_id TEXT,
    studio_id TEXT REFERENCES studios (id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    body TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'in_review', 'approved', 'rejected', 'archived')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE
);

CREATE TABLE media_assets (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('image', 'video', 'audio', 'voice', 'subtitle', 'other')),
    storage_path TEXT NOT NULL DEFAULT '',
    mime_type TEXT NOT NULL DEFAULT '',
    license TEXT NOT NULL DEFAULT '',
    attribution TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE video_projects (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    channel_id TEXT,
    studio_id TEXT REFERENCES studios (id) ON DELETE SET NULL,
    script_id TEXT REFERENCES scripts (id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    format TEXT NOT NULL DEFAULT 'short_9x16' CHECK (format IN ('short_9x16', 'long_16x9')),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'in_production', 'awaiting_review', 'approved', 'rejected', 'rendered', 'uploaded', 'failed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (id, user_id),
    FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE
);
CREATE INDEX idx_video_projects_user_status ON video_projects (user_id, status);

CREATE TABLE render_jobs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    video_project_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    FOREIGN KEY (video_project_id, user_id) REFERENCES video_projects (id, user_id) ON DELETE CASCADE
);

CREATE TABLE approvals (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    video_project_id TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (video_project_id, user_id) REFERENCES video_projects (id, user_id) ON DELETE CASCADE
);

CREATE TABLE uploads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    channel_id TEXT NOT NULL,
    video_project_id TEXT,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'uploading', 'uploaded', 'failed')),
    privacy_status TEXT NOT NULL DEFAULT 'private' CHECK (privacy_status = 'private'),
    youtube_video_id TEXT,
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    uploaded_at TEXT,
    FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE,
    FOREIGN KEY (video_project_id, user_id) REFERENCES video_projects (id, user_id) ON DELETE CASCADE
);

CREATE TABLE schedules (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    channel_id TEXT NOT NULL,
    video_project_id TEXT,
    scheduled_for TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'cancelled', 'done')),
    created_at TEXT NOT NULL,
    FOREIGN KEY (channel_id, user_id) REFERENCES channels (id, user_id) ON DELETE CASCADE,
    FOREIGN KEY (video_project_id, user_id) REFERENCES video_projects (id, user_id) ON DELETE CASCADE
);

CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT REFERENCES users (id) ON DELETE CASCADE,
    event TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    ip_hash TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_audit_user_time ON audit_log (user_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- Phase 2 authentication tables
-- ---------------------------------------------------------------------------

CREATE TABLE email_tokens (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK (purpose IN ('verify_email', 'reset_password')),
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);
CREATE INDEX idx_email_tokens_user ON email_tokens (user_id, purpose, created_at DESC);

CREATE TABLE login_challenges (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    consumed_at TEXT,
    ip_hash TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_login_challenges_user ON login_challenges (user_id, consumed_at);

CREATE TABLE recovery_codes (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    used_at TEXT
);
CREATE INDEX idx_recovery_codes_user ON recovery_codes (user_id, used_at);

CREATE TABLE oauth_states (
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
);
CREATE INDEX idx_oauth_states_expiry ON oauth_states (expires_at);

CREATE TABLE youtube_connect_states (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    state_hash TEXT NOT NULL UNIQUE,
    code_verifier TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);
CREATE INDEX idx_youtube_connect_states_user ON youtube_connect_states (user_id, used_at);
CREATE INDEX idx_youtube_connect_states_expiry ON youtube_connect_states (expires_at);

CREATE TABLE rate_limit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope TEXT NOT NULL,
    identity_hash TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX idx_rate_limit_lookup ON rate_limit_events (scope, identity_hash, created_at);

INSERT INTO studios (id, slug, name, tagline, phase, is_active, sort_order) VALUES
    ('studio-islamic', 'islamic', 'Islamic Studio', 'Quran, duas, hadith, history and educational reminders with source verification.', 4, 0, 1),
    ('studio-cartoon', 'cartoon', 'Cartoon & Animation Studio', 'Original cartoon stories, recurring characters and children''s animation.', 4, 0, 2),
    ('studio-story', 'story', 'Story Studio', 'Fiction, suspense, mystery, adventure and moral storytelling.', 4, 0, 3),
    ('studio-comedy', 'comedy', 'Comedy Studio', 'Original comedy scripts, sketches and short humorous stories.', 4, 0, 4),
    ('studio-facts', 'facts', 'Facts & Knowledge Studio', 'Science, technology and history explainers with source checking.', 4, 0, 5),
    ('studio-motivation', 'motivation', 'Motivation Studio', 'Original motivational stories and educational life lessons.', 4, 0, 6),
    ('studio-trending', 'trending', 'Trending Content Studio', 'Trend research with recorded sources, dates and original ideas.', 7, 0, 7),
    ('studio-custom', 'custom', 'Custom Studio', 'A configurable studio for your own niche, audience and language.', 4, 0, 8);
