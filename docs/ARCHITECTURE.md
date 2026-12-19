# Architecture

## Overview
NOVA AI Studios is a local Flask app with server-rendered Jinja templates and a SQLite database. Phase 2 adds secure authentication flows while keeping the app local/free-first. Phase 3 adds a read-only YouTube channel manager (local/mock-verified; live OAuth unverified).

## Layout
- `run.py` - local entrypoint
- `nova/__init__.py` - app factory, error handlers, template globals
- `nova/config.py` - env/default config
- `nova/db.py` - SQLite connection, migrations, backup/restore helpers
- `nova/schema.sql` - schema v6 (additive migrations from earlier versions)
- `nova/auth.py` - users, passwords (scrypt), sessions, tokens, 2FA, OAuth state/link helpers
- `nova/security.py` - CSRF, rate limiting, security headers
- `nova/emailer.py` - provider-independent email delivery (outbox/smtp/none)
- `nova/google_oauth.py` - Google OAuth/OIDC helpers (state/nonce/PKCE, ID token verification)
- `nova/totp.py` - TOTP/RFC6238 helpers
- `nova/services.py` - dashboard/export/read models
- `nova/routes/` - public/auth/dashboard/settings/module routes
  - `routes/studios.py` - Phase 4 studio project workspaces (local, user-scoped)
  - `routes/intelligence.py` - Phase 5 channel intelligence dashboard (saved snapshots/videos, refresh, error handling)
  - `routes/production.py` - Phase 6 local video production + FFmpeg render jobs
  - `routes/research.py` - Phase 7 source-recorded research records
  - `routes/library.py` - Phase 8 private media library/upload manager
  - `routes/assistant.py` - Phase 9 local rule-based Studio Assistant
  - `routes/modules.py` - Phase 3 channels + remaining placeholders wiring
- `nova/templates/` + `nova/static/` - UI
- `scripts/` - doctor/backup
- `tests/` - unittest suite

## Request/data flow
- Browser -> Flask route -> server-side validation/authz -> SQLite.
- Auth session is an opaque cookie; DB stores only token hash.
- CSRF token is stored in signed session and validated on unsafe methods.
- Rate limiter records keyed hashes in SQLite (`rate_limit_events`).

## Data model (key tables)
- `users`, `profiles`, `user_settings`
- `sessions` (server-side auth sessions)
- `email_tokens` (verify/reset, hashed, expiry, single-use)
- `login_challenges` (pending 2FA)
- `recovery_codes` (hashed, single-use)
- `oauth_states` (state/nonce/PKCE, expiry, single-use)
- `oauth_connections` (Google/YouTube link, encrypted tokens at rest)
- `youtube_connect_states`, `youtube_pending_selections` (Phase 3 OAuth/selection flow)
- `channels`, `channel_snapshots` (Phase 3/5 data structures)
- `audit_log`
- Future content tables for Phases 4–9 exist in schema but workflows are not fully implemented.

## Security boundaries
- Browser is untrusted; ownership enforced server-side by `user_id`.
- Google/SMTP are optional external systems, disabled/misconfigured by default.
- No YouTube/AI provider calls in Phase 2.

## Migrations
- `init_db()` applies schema v6 for fresh DBs, or migrates additively v1→v2→v3→v4→v5→v6 for existing DBs.
- Before migrating an existing populated DB, a verified backup is created.
