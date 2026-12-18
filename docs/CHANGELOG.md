# Changelog

## 0.2.0 — 2026-12-10 (Phase 2)

### Added
- Email verification flow (hashed single-use tokens, expiry, resend, rate limits).
- Password reset flow (hashed single-use tokens, expiry, generic response, session revocation).
- TOTP 2FA setup/confirm/disable and single-use recovery codes.
- Google OAuth 2.0 / OpenID Connect flow (authorization code + PKCE + state + nonce + ID token verification). Disabled by default until owner config.
- DB-backed rate limiter and additional security/audit events.
- Phase 2 tests (email/reset/2FA/OAuth/isolation/migration/security).

### Fixed
- `reset_password` template email lookup bug (used token row instead of user).
- `create_login_challenge` parameter bug that broke 2FA challenge creation.

### Security
- Session rotation/invalidation on sensitive auth changes.
- Cross-user isolation and IDOR regression tests.
- No secrets/tokens/passwords in logs or exports.

## 0.1.0 — 2026-05-13 (Phase 1)

- Initial NOVA AI Studios foundation: Flask app, SQLite schema v1, account system, dashboard shell, docs, tests, backup/doctor scripts.
