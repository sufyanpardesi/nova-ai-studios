# Testing

## Running the suite

```bash
cd ~/projects/nova-ai-studios
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

Latest executed result in this environment (after Phase 8 implementation, 2026-12-19):

```
Ran 207 tests in 305.669s
OK
```

Additional targeted/functional verification executed in this same pass:
- `tests.test_schema` and `tests.test_pages` targeted run: `Ran 31 tests ... OK`.
- Real FFmpeg render smoke (temp isolated app/DB/data dir, no real user files touched): render job succeeded, MP4 output created (size > 0), output asset registered, project marked rendered.

The suite uses the standard library `unittest` and Flask's test client. It
creates a fresh temporary database per test and removes it afterwards, so the
real `data/` directory is not touched.

## Test files

| File | Focus |
| --- | --- |
| `tests/common.py` | Shared base class, temp config, CSRF/login helpers, DB helpers. |
| `tests/oauth_helpers.py` | Shared OAuth/JWKS mocking helpers. |
| `tests/test_schema.py` | Schema version 6, table set, studio seed, foreign keys, composite tenant keys, private-upload CHECK, idempotent init. |
| `tests/test_auth.py` | Registration, cookie flags, hashed tokens, duplicate email, weak/mismatched passwords, terms, XSS escaping, login/logout, generic errors, safe redirects, expiry, idle timeout, password change, session revocation, secure cookie mode, rate limits. |
| `tests/test_email_flows.py` | Email verification token hashing/expiry/single-use/resend, reset token hashing/expiry/single-use, reset session invalidation, generic unknown-email response, disabled backend honesty. |
| `tests/test_gmail_smtp.py` | SMTP/Gmail delivery path behavior with mocked/local-safe checks (no real Gmail send required). |
| `tests/test_2fa.py` | TOTP setup/activation, invalid codes, replay rejection, recovery-code single use, login challenge flow, disable/regenerate guards. |
| `tests/test_oauth.py` | OAuth state validation, callback errors, invalid/expired ID token cases, unverified Google email, duplicate linking, safe account linking. |
| `tests/test_totp.py` | RFC test vectors / TOTP helper correctness. |
| `tests/test_phase2_security.py` | CSRF, session rotation, login/reset/2FA throttling, security headers, safe error handling. |
| `tests/test_isolation.py` | Two-account isolation for dashboard, export, audit log, session revocation, and IDOR-style access attempts. |
| `tests/test_privacy.py` | Export contents and secret exclusion, CSRF on export, deletion confirmation and full cascade. |
| `tests/test_pages.py` | Landing/auth honesty, Google status/disabled behavior, health, robots, 404, security headers, app pages, zero-value dashboard, module empty states, studio catalog workspace state, settings/security/help state, profile validation, auth redirects. |
| `tests/test_migration.py` | v1->v2/v3/v4/v5/v6 migration paths preserve existing users/data and add phase structures. |
| `tests/test_backup.py` | Backup file/mode/metadata, integrity check, non-overwrite behavior, missing DB error. |
| `tests/test_youtube_channels.py` | YouTube channel connect/select/disconnect/sync flow (mocked/local), ownership and state handling. |
| `tests/test_studios.py` | Phase 4 studio workspaces: catalog page, project create/edit, user scoping (IDOR), validation, auth required. |
| `tests/test_intelligence.py` | Phase 5 channel intelligence: auth, empty state, saved snapshot/metric rendering with unavailable labels, refresh blocked when disabled, mocked YouTube refresh saves real snapshots/videos, ownership enforcement, quota error handling with no fake data saved. |
| `tests/test_production.py` | Phase 6 production workflow: project/script/scene/render-job handling, local render path behavior, validation and user scoping. |
| `tests/test_research.py` | Phase 7 research: source-recorded CRUD/search/filter/export behavior and user isolation. |
| `tests/test_library.py` | Phase 8 library: upload/download/rename/delete/search, validation, safe storage paths, user isolation. |
| `tests/test_assistant.py` | Phase 9 assistant: local rule-based replies, conversation history, user-scoped workspace context, no external provider requirement. |

## What is verified by execution

- Phase 1 flows still pass (auth, pages, privacy, isolation, backup, schema).
- Registration/login/logout, server-side sessions, CSRF, security headers.
- Email verification tokens are random, stored hashed, expire, and are single-use.
- Password reset tokens are random, stored hashed, expire, are single-use, and revoke sessions.
- 2FA (TOTP) setup requires valid code before activation; recovery codes are hashed and single-use.
- OAuth state/nonce/PKCE validation and ID-token claim/signature checks (mocked HTTP/JWKS).
- Cross-user isolation and IDOR-style checks for sessions/export/delete-sensitive flows.
- Rate limiting returns 429 for abusive repeated attempts.
- Backups pass integrity check and are never overwritten.

## Mocked vs real integration

- **Mocked (automated):** Google token exchange and JWKS/ID-token verification use injected fake HTTP responses/JWKS in tests. This verifies the code paths, not Google's live service.
- **Not executed (real):** A real Google OAuth browser redirect/callback with owner credentials was **not** run in this environment (no owner Google credentials configured). Do not claim live Google sign-in works until that is tested.
- **Email delivery:** Local `outbox` backend was exercised by tests. Real SMTP delivery was not executed.

## Deliberate gaps

1. **No browser-engine test.** No Chromium/Playwright available here, so real-browser visual/mobile/CSP-engine behavior was not automated.
2. **No load/concurrency stress test** beyond SQLite WAL/busy-timeout behavior.
3. **No real Google OAuth live test** (credentials not configured).
4. **No real SMTP delivery test** (no SMTP configured).

Do not describe these as passing; they were not executed.

## Manual smoke test

```bash
python scripts/doctor.py
python run.py
```

Then in a browser: register, verify email (outbox), sign out, sign in, forgot/reset password, enable 2FA, sign in with 2FA, revoke a session, export JSON, and (on a throwaway account) delete the account. Confirm `/auth/google` shows the honest "not configured" page when Google is not enabled.
