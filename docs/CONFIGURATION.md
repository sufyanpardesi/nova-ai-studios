# Configuration

Configuration comes from environment variables and, for tests, a dictionary
passed to `create_app()`. The app does **not** parse `.env` itself; use your
shell, a process manager or `env $(grep -v '^#' .env | xargs -d '\n')` style
loading if you keep a file.

`.env.example` is a safe template. Never commit a filled-in `.env`.

## Server

| Variable | Default | Meaning |
| --- | --- | --- |
| `NOVA_HOST` | `127.0.0.1` | Bind address used by `run.py`. |
| `NOVA_PORT` | `4000` | Port used by `run.py`. |
| `NOVA_DEBUG` | off | Enables Flask debug/reload behaviour in `run.py`. Never enable for untrusted users. |
| `NOVA_TESTING` | off | Test mode. Do not set in normal use. |

## Storage

| Variable | Default | Meaning |
| --- | --- | --- |
| `NOVA_DATA_DIR` | `<project>/data` | Directory for database, key, backups and local outbox. Created with mode `0700`. |
| `NOVA_DB_PATH` | `<data>/nova.db` | Explicit SQLite file path. |

## Session and cookies

| Variable | Default | Meaning |
| --- | --- | --- |
| `NOVA_SECRET_KEY` | generated | Session signing key. Must be at least 32 characters to be accepted. If unset, a random key is generated once at `data/secret_key`. |
| `NOVA_COOKIE_SECURE` | `0` | Set to `1` when serving over HTTPS so cookies receive `Secure`. |
| `NOVA_PUBLIC_BASE_URL` | `http://127.0.0.1:4000` | Absolute base URL used in verification/reset links. Set to your real HTTPS origin in production. |

Internal defaults (not environment variables):

- Auth cookie name `nova_session`; pending-2FA cookie name `nova_login`; flash cookie name `nova_flash`.
- Session absolute lifetime 14 days; idle lifetime 7 days.
- Login 2FA challenge lifetime 10 minutes.
- Email verification token lifetime 24 hours.
- Password reset token lifetime 30 minutes.
- OAuth state/nonce/PKCE record lifetime 10 minutes.
- `SameSite=Lax`, `HttpOnly`, `Path=/`; `Secure` when HTTPS is configured.
- Request body limit 64 KiB.

## Email delivery

| Variable | Default | Meaning |
| --- | --- | --- |
| `EMAIL_BACKEND` (or `NOVA_EMAIL_BACKEND`) | `outbox` | `outbox` (local dev), `smtp` (real SMTP), or `none` (disabled). |
| `SMTP_HOST` | empty | SMTP host. Gmail: `smtp.gmail.com`. |
| `SMTP_PORT` | `587` | SMTP port. Gmail STARTTLS: `587`. |
| `SMTP_USERNAME` | empty | SMTP username (Gmail address). |
| `SMTP_APP_PASSWORD` | empty | Gmail App Password (NOT normal Gmail password). |
| `MAIL_FROM_ADDRESS` | empty | From email address. |
| `MAIL_FROM_NAME` | `NOVA AI Studios` | Sender display name. |
| `SMTP_TIMEOUT` | `15` | SMTP timeout seconds. |
| `SMTP_USE_TLS` | `1` | STARTTLS enabled (recommended for Gmail). |

Notes:
- `outbox` writes private JSON files under `data/outbox/` (local dev only, no real send).
- If `smtp` is selected but SMTP config is missing, NOVA falls back to local outbox (honest status shown).
- If SMTP is configured but delivery fails, NOVA does **not** mark email as delivered; it preserves a local outbox copy for recovery and records failure.
- Never put real secrets in `.env.example`, git, logs, or chat.

### Gmail SMTP setup (owner action)
1. Enable 2-Step Verification on the Google account (Google Account > Security). Gmail App Password generally requires 2-Step Verification.
2. Create an App Password (Google Account > Security > 2-Step Verification > App passwords).
3. Put values in server-side `.env` (do not share with ChatGPT/OpenCode):
   ```bash
   EMAIL_BACKEND=smtp
   SMTP_HOST=smtp.gmail.com
   SMTP_PORT=587
   SMTP_USERNAME=your_gmail_address@gmail.com
   SMTP_APP_PASSWORD=your_16_char_app_password
   MAIL_FROM_ADDRESS=your_gmail_address@gmail.com
   MAIL_FROM_NAME=NOVA AI Studios
   SMTP_TIMEOUT=15
   NOVA_PUBLIC_BASE_URL=http://127.0.0.1:4000
   ```
4. Restart NOVA.
5. Test by registering/verifying/resetting password from the app.
6. Confirm email arrives in Gmail Inbox (or Spam/Promotions first time) and that app shows delivered status only on real success.

Never use your normal Gmail password. Never hardcode credentials.

## Google OAuth (Phase 2)

Google sign-in is disabled by default. It only becomes active when **all** of
these are true: client ID set, client secret set, redirect URI set, and
`NOVA_GOOGLE_OAUTH_ENABLED=1`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `NOVA_GOOGLE_OAUTH_ENABLED` | `0` | Explicit enable flag. Must be `1` to activate. |
| `NOVA_GOOGLE_CLIENT_ID` | empty | OAuth client id, server-side only. |
| `NOVA_GOOGLE_CLIENT_SECRET` | empty | OAuth client secret, server-side only. Never expose in browser/JS/chat. |
| `NOVA_GOOGLE_REDIRECT_URI` | empty | Must match the Google Cloud Console value exactly. |

### Exact Google Cloud setup (owner action, no secrets in chat)

1. Open Google Cloud Console and create/select a project you own.
2. Configure the OAuth consent screen.
   - User type: choose what fits your use (External for personal/testing).
   - Add app name, support email, developer email.
   - Scopes: add only `openid`, `email`, `profile`. Do **not** add YouTube scopes in Phase 2.
   - Add your own Google account as a test user while the app is in testing mode.
3. Create OAuth client credentials.
   - Type: **Web application**.
   - Authorized JavaScript origins: your app origin (local dev: `http://127.0.0.1:4000`).
   - Authorized redirect URI: must be exactly your callback URL, e.g. local dev:
     `http://127.0.0.1:4000/auth/google/callback`
4. Copy the client ID and client secret into server-side environment variables only (never in chat).
5. Set:
   ```bash
   export NOVA_GOOGLE_OAUTH_ENABLED=1
   export NOVA_GOOGLE_CLIENT_ID="...your client id..."
   export NOVA_GOOGLE_CLIENT_SECRET="...your client secret..."
   export NOVA_GOOGLE_REDIRECT_URI="http://127.0.0.1:4000/auth/google/callback"
   export NOVA_PUBLIC_BASE_URL="http://127.0.0.1:4000"
   ```
6. Restart NOVA.
7. Test the full browser flow: click "Continue with Google" -> Google consent -> callback -> NOVA session.
8. Confirm the audit log records the OAuth event and no secret appears in logs.

Production notes:
- Use HTTPS and set `NOVA_COOKIE_SECURE=1`.
- Use your real HTTPS origin and callback URI in both Google Console and env vars.
- Keep the consent screen in testing mode unless you intend to publish it.
- Google quotas/consent-screen policies are external and may change; see `docs/FREE_LIMITATIONS.md`.

## Rate limits

Defaults (DB-backed sliding window, shared across processes using the same SQLite DB):

| Scope | Limit | Window |
| --- | --- | --- |
| `login` | 10 | 15 minutes |
| `register` | 5 | 1 hour |
| `password` | 5 | 15 minutes |
| `delete` | 3 | 1 hour |
| `email` | 5 | 1 hour |
| `reset` | 5 | 1 hour |
| `oauth` | 20 | 15 minutes |
| `totp` | 8 | 15 minutes |
| `default` | 60 | 1 minute |

Tests can override via the `RATE_LIMITS` config key. The backend is selected by
`RATE_LIMIT_BACKEND` (`database` default, `memory` available for tests).

## YouTube Channel OAuth (Phase 3, read-only)

YouTube connection is separate from Google sign-in. It is disabled by default and
only works when all required config is present.

| Variable | Purpose |
| --- | --- |
| `NOVA_YOUTUBE_OAUTH_ENABLED` | Explicit enable flag (`1` to enable). |
| `NOVA_YOUTUBE_CLIENT_ID` | Google OAuth client ID (or reuse `NOVA_GOOGLE_CLIENT_ID`). |
| `NOVA_YOUTUBE_CLIENT_SECRET` | Google OAuth client secret (or reuse `NOVA_GOOGLE_CLIENT_SECRET`). |
| `NOVA_YOUTUBE_REDIRECT_URI` | Exact redirect URI (HTTPS in production). |
| `NOVA_TOKEN_ENCRYPTION_KEY` | 32-byte key (urlsafe base64 or hex) for token encryption at rest. |

Notes:
- Scope is read-only: `https://www.googleapis.com/auth/youtube.readonly`.
- No upload/publish/channel-settings/write actions are implemented.
- If encryption key is missing/invalid, secure token persistence is disabled.
- YouTube Data API has quota limits; quota exhaustion returns an error, not fake data.
- Do not enable Google Cloud billing for this feature.

`AI_PROVIDERS_ENABLED` is hard-coded `False`. No AI/voice/trend/analytics provider is configured.

## Precedence

1. Explicit `create_app()` overrides (highest).
2. Environment variables.
3. Built-in defaults.

`SECRET_KEY` has one extra rule: an environment value shorter than 32
characters is ignored and the generated key file is used instead.

## Changing the signing key

Replacing `data/secret_key` (or setting a different `NOVA_SECRET_KEY`) invalidates
all existing signed cookies. Active DB sessions remain revocable server-side but
clients will need to sign in again.
