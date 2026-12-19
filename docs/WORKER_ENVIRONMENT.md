# Worker Runtime Environment Variables & Secrets

No real secret or API key is present in any project file. Values below are names/descriptions only.

## Required / M1-relevant

| Name | Kind | Purpose | Notes |
| --- | --- | --- | --- |
| `NOVA_SECRET_KEY` | Worker **Secret** | Session signing key | Set out-of-band (`wrangler secret put NOVA_SECRET_KEY` after approval). If absent or shorter than 32 chars, `worker/entry.py` generates an in-memory placeholder — sessions will not survive across isolates. Never stored in a file. |
| `NOVA_PUBLIC_BASE_URL` | var | Absolute HTTPS origin used in links | `wrangler.jsonc` currently holds the placeholder `https://REPLACE-WITH-YOUR-SUBDOMAIN.workers.dev`; replace only with owner approval. |
| `NOVA_COOKIE_SECURE` | var | Secure session cookies | Set to `"1"` in `wrangler.jsonc`; parsed as true for `1/true/yes/on`. |
| `NOVA_WORKER_DATA_DIR` | optional var | Ephemeral data directory | Defaults to `/tmp/nova-worker-m1`; the Worker uses a **file-backed** SQLite database here, not `:memory:`. Nothing is persisted between isolates. |

## Local development only (not needed in the Worker)

`NOVA_DATA_DIR`, `NOVA_DB_PATH`, `NOVA_TESTING`, `NOVA_DEBUG`, `NOVA_HOST`, `NOVA_PORT`. These keep the local Flask + SQLite app separate from the Worker. The real `data/` directory is never used by `worker/entry.py`.

## Disabled integrations (Phase 2/3, out of M1 scope)

| Prefix | Purpose | State |
| --- | --- | --- |
| `EMAIL_BACKEND`, `SMTP_*`, `MAIL_*` | Email delivery | Default `outbox` writes files under `data/outbox`, which is unsuitable for an ephemeral Worker; SMTP needs owner-configured credentials. No real delivery configured. |
| `NOVA_GOOGLE_CLIENT_ID`, `NOVA_GOOGLE_CLIENT_SECRET`, `NOVA_GOOGLE_REDIRECT_URI`, `NOVA_GOOGLE_OAUTH_ENABLED` | Google sign-in | Disabled by default; no credentials present. |
| `NOVA_YOUTUBE_CLIENT_ID`, `NOVA_YOUTUBE_CLIENT_SECRET`, `NOVA_YOUTUBE_REDIRECT_URI`, `NOVA_YOUTUBE_OAUTH_ENABLED`, `NOVA_TOKEN_ENCRYPTION_KEY` | Read-only YouTube connection | Disabled by default; no credentials or encryption key present. |

## Safety rules

- No D1 binding, no Cloudflare login/API/deployment and no billing were performed during preparation.
- Secrets belong in Worker Secrets or server-side environment variables only — never in `wrangler.jsonc`, `pyproject.toml`, lock files, templates or chat messages.
