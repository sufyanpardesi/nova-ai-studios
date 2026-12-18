# NOVA AI Studios

A local, multi-user workspace for planning and producing original YouTube content.
This repository contains **Phase 1 + Phase 2 + Phase 3 (My Channels)**: foundation,
secure account system, email verification, password recovery, TOTP 2FA, Google OAuth
sign-in scaffolding, and a read-only YouTube channel connection manager (disabled until
owner-configured).

> **Not built yet:** YouTube channel connection, content generation, AI video,
> trend research engine, uploads/automation, analytics. Google sign-in code exists
> but is **disabled by default** and must not be claimed live until real credentials
> and a real browser OAuth flow are tested.

- **Stack:** Python 3.10+ (tested on 3.14.10), Flask 3.1.3, standard-library `sqlite3`
- **Runtime dependencies:** Flask only
- **Network calls at runtime:** none by default (Google OAuth / SMTP only when explicitly configured)
- **Database:** local SQLite, WAL mode, foreign keys enforced, schema v2 migrations
- **Tests:** `python -m unittest discover -s tests -p 'test_*.py' -v` (see [docs/TESTING.md](docs/TESTING.md))

## Quick start

```bash
cd ~/projects/nova-ai-studios
python3 -m venv .venv          # optional
. .venv/bin/activate
pip install -r requirements.txt
python run.py
```

Open <http://127.0.0.1:4000>. First run creates `data/nova.db` and a private
`data/secret_key`.

Useful commands:

```bash
python scripts/doctor.py                 # read-only environment/database check
python scripts/backup.py --label manual  # verified timestamped backup
python -m unittest discover -s tests -p 'test_*.py' -v
```

## What is implemented

| Area | Status |
| --- | --- |
| Landing page and pricing-free positioning | Live |
| Registration, login, logout (email + password) | Live |
| Email verification (hashed single-use token, expiry, resend) | Live (local outbox by default) |
| Password reset (hashed single-use token, expiry, session revocation) | Live (local outbox by default) |
| TOTP 2FA + single-use recovery codes | Live |
| Google OAuth 2.0/OIDC code flow (state/nonce/PKCE, ID token verification) | Implemented, **disabled until configured** |
| Server-side sessions, password hashing, CSRF, rate limits, security headers | Live |
| Profile, locale/timezone, password change/set | Live |
| Session list, revoke one device, revoke others | Live |
| JSON data export and permanent account deletion | Live |
| Audit log visible in Security & Privacy | Live |
| 14-entry navigation and per-module "coming soon" pages | Live |
| Content studio catalog (8 studios, none active) | Live |
| Channel manager, trends, calendar, generator, library, review, uploads, analytics | Not built (Phase 3–8) |
| YouTube API, video rendering, AI/voice engines | Not built |

## Documentation

- [INSTALLATION](docs/INSTALLATION.md)
- [ARCHITECTURE](docs/ARCHITECTURE.md)
- [SECURITY](docs/SECURITY.md)
- [PRIVACY](docs/PRIVACY.md)
- [CONFIGURATION](docs/CONFIGURATION.md)
- [TESTING](docs/TESTING.md)
- [ROADMAP](docs/ROADMAP.md)
- [FREE_LIMITATIONS](docs/FREE_LIMITATIONS.md)
- [CHANGELOG](docs/CHANGELOG.md)
- [REPORT_UR](REPORT_UR.md) (Phase 1 report)
- [PHASE2_REPORT_UR.md](PHASE2_REPORT_UR.md) (Phase 2 report)

## Scope and safety

- This project lives in `~/projects/nova-ai-studios` and is separate from other projects.
- No subscription, payment flow, or paid API dependency.
- Never asks for a Gmail password. Google credentials belong in server-side env vars only.
- Religious content studios carry source-first rules (no invented Quran/Hadith text).
