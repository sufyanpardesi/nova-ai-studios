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

## Phase 3 — YouTube channel manager (Implemented in code; live Google/YouTube OAuth unverified)

- Real Google connection (owner-configured), explicit channel-selection flow, encrypted token storage at rest.
- Channel metadata sync with explicit quotas and no fake analytics.
- Local/mock end-to-end verification only; live owner OAuth remains unverified.

## Phase 4 — Content studios (Delivered locally; deeper automation planned)

- Delivered locally: per-studio project workspaces (8 studios), project create/edit/list, format/language/template selection, source/reference notes, user-scoped storage.
- Still planned: studio-specific generation workflows, script/asset pipelines, and deeper studio automation.

## Phase 5 — Channel intelligence (Delivered locally; live API unverified)

- Delivered locally: channel intelligence page, saved channel snapshots, real-metric extraction (no fabricated stats), unavailable-metric labels, saved authorized video metadata listing, refresh flow using existing read-only YouTube OAuth/token architecture, quota/reauth/error handling.
- Live YouTube API/OAuth remains **UNVERIFIED** without real owner credentials/browser flow.
- Still planned: richer historical analytics/charts from real collected data over time.

## Phase 6 — AI video production (Delivered locally as basic workflow; advanced AI not built)

- Delivered locally: project CRUD, script/scene/narration/subtitle editing, render job creation/tracking, actual local FFmpeg MP4 render when available, output validation and library asset registration.
- Limits: no paid AI APIs; render is simple local FFmpeg composition (solid background + silent audio), not advanced AI-generated visuals.

## Phase 7 — Trend research engine (Delivered locally; live trend APIs not connected)

- Delivered locally: source-recorded research records, topic/source/notes/timestamp, search/filter, CSV export, user isolation.
- Limits: no fake trend metrics; external live trend APIs not configured/verified.

## Phase 8 — Library and upload manager (Partially delivered)

- Delivered locally: private library uploads/listing/search/download/rename/delete, metadata, storage usage, type/size validation, safe paths, user isolation.
- Still planned/coming soon: Review & Approval, Upload Manager queue, Upload History, Analytics, Content Calendar, YouTube upload/publish workflow.
- Limits: no cloud storage; no public publishing.

## Phase 9 — Studio assistant (Delivered locally as rule-based assistant)

- Delivered locally: local rule-based assistant using user workspace data, conversation history, provider status, no paid API.
- Limits: no external LLM provider configured; responses are local guidance, not AI model generation.

## Non-goals (all phases)

- No paid subscriptions, no payment collection.
- No hidden cloud dependency.
- No fabricated analytics, trends, or religious text.
