# Installation

## Requirements
- Python 3.10+ (tested on 3.14.10)
- pip
- No paid services required

## Setup

```bash
cd ~/projects/nova-ai-studios
python3 -m venv .venv          # optional
. .venv/bin/activate
pip install -r requirements.txt
python run.py
```

Open `http://127.0.0.1:4000`.

First run creates:
- `data/nova.db` (SQLite, schema v2)
- `data/secret_key` (private session signing key)

## Useful commands

```bash
python scripts/doctor.py                 # read-only checks
python scripts/backup.py --label manual  # verified backup (never overwrites)
python -m unittest discover -s tests -p 'test_*.py' -v
```

## Local development email (default)
`NOVA_EMAIL_BACKEND=outbox` writes verification/reset messages as private JSON files in `data/outbox/`. No email leaves the device.

## Real SMTP (optional)
Set `NOVA_EMAIL_BACKEND=smtp` and configure SMTP env vars (see `CONFIGURATION.md`). If misconfigured, delivery fails honestly.

## Google sign-in (optional, owner-configured)
Google sign-in is disabled by default. Follow the exact setup in `CONFIGURATION.md`. Do not enable until credentials are configured and the real browser flow is tested.

## Production notes
- Use HTTPS and set `NOVA_COOKIE_SECURE=1`.
- Set strong `NOVA_SECRET_KEY` and real `NOVA_PUBLIC_BASE_URL`.
- Run behind a hardened WSGI server/reverse proxy.
- Protect `data/` and backups.
