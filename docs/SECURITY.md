# Security

This document describes controls that **exist** in Phase 1/2 code and the risks
that remain. It is not a claim of perfect security.

## Assets

- Account email, password hash, profile data.
- Session tokens (only hashes at rest) and keyed network fingerprints.
- Email verification/reset tokens (only hashes at rest), OAuth state/nonce/PKCE records.
- TOTP secret (stored server-side for verification) and recovery code hashes.
- User-owned content rows and audit events.
- The database file and session signing key.

## Trust boundaries

- The browser is untrusted. All validation and authorization happen on the server.
- The local device/filesystem is trusted for local mode. Protect OS access and disk.
- Google OAuth and SMTP are optional external boundaries; they are only used when explicitly configured.

## Implemented controls

### Passwords
- `scrypt` hash with per-password random salt; constant-time verification.
- Minimum 10 chars, max 128, common-password/local-part checks.
- Passwords never logged, exported, or stored in plaintext.

### Email verification
- Secure random token, only SHA-256 hash stored in DB.
- Expiry (24h), single-use consume, resend invalidates prior unused tokens.
- Rate-limited resend.

### Password recovery
- Secure random token, only hash stored, short expiry (30 min), single-use.
- Generic response does not reveal whether email exists.
- All sessions revoked after successful reset; audit event recorded.
- Reset links delivered only via configured backend (local outbox/SMTP/none).

### Two-factor authentication (2FA)
- TOTP (RFC 6238) with server-side secret, 30s step, ±1 window.
- Setup requires confirming a valid code before activation.
- Recovery codes generated once, stored as salted hashes, single-use.
- Disable/regenerate requires password (when set) and valid code.
- TOTP replay rejected by tracking last accepted step.

### Google OAuth (when enabled by owner)
- Authorization Code flow with PKCE (S256), server-side state and nonce.
- ID token signature verified against Google JWKS (RS256) with stdlib implementation.
- Validates issuer, audience, expiry, issued-at, nonce, email, email_verified.
- Scopes limited to `openid email profile` (no YouTube scope in Phase 2).
- Callback rejects invalid/expired/replayed state and invalid tokens.
- Google account linking requires signed-in ownership or verified-email safe match; unverified local accounts are not auto-linked.

### Sessions
- 256-bit random opaque tokens; only SHA-256 hashes stored.
- Server-side revocation, absolute expiry (14 days) and idle expiry (7 days).
- Session rotated on login/2FA completion/sensitive security changes as implemented.
- All sessions revoked on password reset; other sessions revoked on password change.
- `HttpOnly`, `SameSite=Lax`, `Path=/`; `Secure` when HTTPS configured.
- Separate `nova_flash` and pending-login `nova_login` cookies.

### CSRF
- Synchronizer token in signed session.
- Global unsafe-method check with constant-time comparison.
- Origin / Sec-Fetch-Site cross-site checks.
- CSRF token rotated after login.

### XSS / content injection
- Jinja autoescaping.
- CSP: default `self`, no inline scripts/styles, `object-src 'none'`, `frame-ancestors 'none'`, `form-action 'self'`.
- Security headers: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `COOP`, `CORP`, `X-Permitted-Cross-Domain-Policies`.
- HSTS only when secure cookies/HTTPS mode is enabled.

### Authorization and tenant isolation
- Every authenticated query filters by session user_id.
- No user IDs trusted from browser for ownership decisions.
- Foreign keys and composite keys enforce ownership at DB level.
- Export returns only requesting user's data; excludes secrets/token hashes/totp secrets.
- Account deletion deletes only the owning user's rows (FK cascade).
- IDOR/cross-user tests cover key flows.

### Abuse resistance
- DB-backed sliding-window rate limits for login/register/password/delete/email/reset/oauth/totp.
- 429 with `Retry-After`.
- The DB backend is shared for processes using the same SQLite DB; it is not a substitute for a dedicated distributed limiter in large deployments.

### Audit
- Security-relevant events recorded (auth, verification, reset, 2FA, OAuth, sessions, export, deletion attempts).
- No passwords, raw tokens, OTPs, or secrets in audit details.

### Database integrity
- Foreign keys enforced on every connection.
- WAL + busy timeout.
- Migrations are additive and transactional where applicable.
- Verified backups before migration/important changes; backups never overwritten.

## Known limitations

1. **No real Google live test performed here** (no owner credentials). Code paths are tested with mocks.
2. **Email delivery depends on owner config.** Default outbox is local-only; SMTP requires correct config.
3. **TOTP secret is stored server-side** (required for verification). DB file must be protected.
4. **Rate limiting is DB-backed** (good for shared SQLite) but not a distributed enterprise limiter.
5. **Local/dev deployment defaults**; public deployment needs HTTPS, hardened WSGI/proxy, secure env handling.
6. **No browser-engine security test** (no Playwright/Chromium). HTTP/template checks were used.
7. **No account lockout workflow beyond rate limits** (by design to avoid easy lockout abuse).
8. **Backups are local and unencrypted.** Protect the device and store copies securely.

## Deployment checklist

- [ ] Serve over HTTPS and set `NOVA_COOKIE_SECURE=1`.
- [ ] Set a strong `NOVA_SECRET_KEY` via server-side secret management.
- [ ] Configure `NOVA_PUBLIC_BASE_URL` to real HTTPS origin.
- [ ] Configure SMTP or confirm outbox is acceptable for local-only use.
- [ ] Configure Google OAuth only with owner-owned credentials; test real flow.
- [ ] Run behind hardened WSGI server and reverse proxy.
- [ ] Protect `data/` permissions and backups.
- [ ] Re-run full test suite after deployment config changes.
