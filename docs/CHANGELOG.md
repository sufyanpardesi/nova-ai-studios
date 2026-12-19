# Changelog

## 0.6.0 — 2026-12-18/19 (Phases 3–9 local implementation baseline, audit stabilization)

### Added
- Phase 3 (local/read-only): YouTube channel connect callback flow, explicit channel selection, encrypted-token storage hooks, channel list/disconnect/sync routes, and mock-tested ownership/state handling.
- Phase 4: Content Studios workspace (8 studios) with per-user project create/edit/list, templates, format/language selection, and source/reference notes.
- Phase 5: Channel Intelligence with saved snapshots, real-metric extraction, unavailable-metric labels, saved authorized video metadata, refresh flow, and quota/reauth/error handling.
- Phase 6: Video Production local workflow (project/script/scene/narration/subtitle save, render jobs, local FFmpeg render when available, output registered as private media asset).
- Phase 7: Trend Research manual/source-recorded workspace (save/list/search/filter/delete/CSV export, timestamps/source fields, no fake trend metrics).
- Phase 8: Video Library private asset manager (upload/list/search/download/rename/delete, type/size validation, safe user-scoped storage).
- Phase 9: Local Studio Assistant (rule-based, uses authenticated user workspace data only, conversation/message history, no external AI provider).
- Schema/migrations extended to v6 (additive): channel selection, snapshots/video metadata, render job metadata, assistant conversations/messages.
- Additional tests for studios, intelligence, production, research, library, assistant, YouTube channel flows, migration, and schema.

### Changed
- Navigation now exposes implemented local modules (Channels/Studios/Intelligence/Video Production/Trend Research/Library/Assistant) while keeping Calendar/Review/Uploads/History/Analytics as honest "Coming soon" pages.
- Documentation updated to reflect local implementation status and live-integration verification limits.

### Security / Safety
- User-scoped DB queries and ownership checks across Phase 4–9 routes.
- Private-by-default local asset handling and upload validation.
- No secrets/tokens exported; no paid APIs added; external OAuth/SMTP/YouTube live flows remain owner-configured and unverified unless explicitly tested.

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
