# NOVA AI Studios

A local, multi-user workspace for planning and producing original YouTube content.
This repository contains **Phases 1–9 local implementation baseline** (Phase 3/5 live external APIs still unverified without owner credentials): foundation,
secure account system, email verification, password recovery, TOTP 2FA, Google OAuth
sign-in scaffolding, read-only YouTube channel connection manager, per-studio project workspaces,
channel-intelligence dashboards, local video production/render workflow, source-recorded research, private media library, and local rule-based Studio Assistant.

> **Status (honest):** Phases 1–2 are implemented locally. Phase 3/5 YouTube OAuth/API flows are implemented and mock-tested but **live UNVERIFIED** without real owner credentials/browser flow. Phase 4 studio workspaces are implemented locally. Phase 6 video production is implemented locally (project/script/scene/subtitle workflow + actual FFmpeg local render when available; no paid AI APIs). Phase 7 research is implemented locally (manual/source-recorded, search/filter/export; no fake trends). Phase 8 library is implemented locally (private uploads/download/rename/delete/search/validation). Phase 9 assistant is implemented locally (rule-based, uses user workspace data, conversation history; no external AI provider).

- **Stack:** Python 3.10+ (tested on 3.14.10), Flask 3.1.3, standard-library `sqlite3`
- **Runtime dependencies:** Flask only
- **Network calls at runtime:** none by default (Google OAuth / SMTP only when explicitly configured)
- **Database:** local SQLite, WAL mode, foreign keys enforced, schema v6.
  Additive migrations preserve data (v1→v2→v3→v4→v5→v6; v6 adds render metadata + assistant conversation tables).
- **Tests:** `197 passed` (latest full run in this environment, 2026-12-19) via `python -m unittest discover -s tests -p 'test_*.py' -v` (see [docs/TESTING.md](docs/TESTING.md))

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
| Content studio catalog (8 studios) + project workspaces (Phase 4) | Live locally (create/edit/list projects per studio; no generation/upload automation) |
| YouTube channel manager (Phase 3) | Implemented in code (local/mock verified); live OAuth unverified |
| Channel intelligence (Phase 5) | Implemented locally (saved snapshots, real metrics/unavailable labels, authorized video metadata, refresh/error/quota handling; live API unverified) |
| Video production (Phase 6) | Implemented locally (project/script/scene/subtitle workflow; local FFmpeg render when available; no paid AI APIs) |
| Trend research (Phase 7) | Implemented locally (source-recorded manual research, search/filter/export; no fake trends) |
| Library (Phase 8) | Implemented locally (private upload/download/rename/delete/search, validation, user isolation) |
| Review/Upload queue/History/Analytics/Calendar (Phase 8) | Coming soon (planned pages only; no upload/publish workflow) |
| Studio assistant (Phase 9) | Implemented locally (rule-based, user-data context, conversation history; no external AI provider) |
| YouTube upload/publish, AI/voice engines, paid APIs | Not built |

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
