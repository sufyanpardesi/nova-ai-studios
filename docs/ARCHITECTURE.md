# Architecture

## Overview
NOVA AI Studios is a local Flask app with server-rendered Jinja templates and a SQLite database. Phase 2 adds secure authentication flows while keeping the app local/free-first.

## Layout
- `run.py` - local entrypoint
- `nova/__init__.py` - app factory, error handlers, template globals
- `nova/config.py` - env/default config
- `nova/db.py` - SQLite connection, migrations, backup/restore helpers
- `nova/schema.sql` - schema v2
- `nova/auth.py` - users, passwords (scrypt), sessions, tokens, 2FA, OAuth state/link helpers
- `nova/security.py` - CSRF, rate limiting, security headers
- `nova/emailer.py` - provider-independent email delivery (outbox/smtp/none)
- `nova/google_oauth.py` - Google OAuth/OIDC helpers (state/nonce/PKCE, ID token verification)
- `nova/totp.py` - TOTP/RFC6238 helpers
- `nova/services.py` - dashboard/export/read models
- `nova/routes/` - public/auth/dashboard/settings/module routes
- `nova/templates/` + `nova/static/` - UI
- `scripts/` - doctor/backup
- `tests/` - unittest suite

## Request/data flow
- Browser -> Flask route -> server-side validation/authz -> SQLite.
- Auth session is an opaque cookie; DB stores only token hash.
- CSRF token is stored in signed session and validated on unsafe methods.
- Rate limiter records keyed hashes in SQLite (`rate_limit_events`).

## Data model (key Phase 2 tables)
- `users`, `profiles`, `user_settings`
- `sessions` (server-side auth sessions)
- `email_tokens` (verify/reset, hashed, expiry, single-use)
- `login_challenges` (pending 2FA)
- `recovery_codes` (hashed, single-use)
- `oauth_states` (state/nonce/PKCE, expiry, single-use)
- `oauth_connections` (Google link)
- `audit_log`
- future content tables (channels/studios/projects/etc.) present but not active in Phase 2

## Security boundaries
- Browser is untrusted; ownership enforced server-side by `user_id`.
- Google/SMTP are optional external systems, disabled/misconfigured by default.
- No YouTube/AI provider calls in Phase 2.

## Migrations
- `init_db()` applies schema v1 or migrates v1->v2 additively.
- Before migrating an existing populated DB, a verified backup is created.
