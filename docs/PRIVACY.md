# Privacy

## What NOVA stores locally (Phase 2)

- Account: email, password hash (scrypt), email verification status/timestamps, 2FA enabled flag, timestamps.
- Profile/settings: display name, bio, locale, timezone, theme/privacy defaults.
- Sessions: server-side session records with token hashes, expiry, last-seen, revoked state, auth method, hashed IP, user-agent.
- Security records: hashed email/reset tokens, hashed recovery codes, login challenges, OAuth state records, audit events.
- Google link (if used): provider account id, email/name/avatar metadata, scopes. No Google password. OAuth tokens are not required in current Phase 2 local flow; fields exist for future phases but are not exposed.
- Future content tables exist in schema but Phase 2 does not populate production content.

## What NOVA does NOT store
- Plaintext passwords.
- Raw session tokens, raw email/reset tokens, raw recovery codes (only hashes).
- Google passwords.
- Payment/billing data.

## Export
`/app/security/export` (POST, CSRF-protected) exports only the signed-in user's own data as JSON. It excludes password hashes, token hashes, TOTP secret, recovery code hashes, and IP hashes.

## Deletion
Account deletion permanently deletes the user row and cascades owned rows (sessions, tokens, challenges, recovery codes, oauth links, audit/content rows). Confirmation requires password (or email confirmation for Google-only accounts without password).

## Logs / audit
Audit log records security events with minimal detail. No passwords/tokens/secrets are logged.

## Local outbox
Default email backend writes local JSON message files under `data/outbox/` (private permissions). These contain the message body (including verification/reset link) because they represent the local delivered message; they are not sent externally.
