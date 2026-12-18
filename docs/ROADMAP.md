# Roadmap

Status labels: **Delivered**, **In progress**, **Planned**.

## Phase 1 — Foundation (Delivered)

- Project structure, docs, local SQLite schema, migrations, backups.
- Account system (email + password, interim), server-side sessions, CSRF, rate limits.
- Profile, security, privacy, export, deletion, audit log.
- Responsive dashboard, navigation and honest empty states.

## Phase 2 — Authentication, multi-user security & account protection (Delivered in code; live Google requires owner config)

- Google OAuth 2.0 / OpenID Connect authorization-code flow (PKCE, state, nonce, ID token verification). Disabled until owner configures credentials and enables.
- Email verification (hashed single-use tokens, expiry, resend, rate limits).
- Password recovery (hashed single-use tokens, expiry, generic responses, session revocation).
- TOTP 2FA + single-use recovery codes.
- Session rotation/invalidation hardening and DB-backed rate limiting.
- Cross-user isolation tests and security regression tests.

## Phase 3 — YouTube channel manager (Planned)

- Real Google connection (owner-configured), channel selection, token storage with encryption at rest.
- Channel metadata sync with explicit quotas and no fake analytics.

## Phase 4 — Content studios (Planned)

- Studio-specific workflows, templates and source/reference fields.

## Phase 5 — Channel intelligence (Planned)

- Real-data insights only; no invented metrics.

## Phase 6 — AI video production (Planned)

- Local/free-first pipeline experiments only where feasible; explicit limits.

## Phase 7 — Trend research engine (Planned)

- Source-recorded trend inputs with dates and attribution.

## Phase 8 — Library and upload manager (Planned)

- Asset library, review gates, manual/approved upload flows (private by default).

## Phase 9 — Studio assistant (Planned)

- Assistant constrained to real project/user data.

## Non-goals (all phases)

- No paid subscriptions, no payment collection.
- No hidden cloud dependency.
- No fabricated analytics, trends, or religious text.
