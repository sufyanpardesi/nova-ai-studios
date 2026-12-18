# Free Limitations

NOVA AI Studios is designed to be free-only at the software/integration level (no subscription, no billing, no paid API dependency added by this project).

## What is free in this repo
- Local app runtime (Flask + SQLite) with no paid dependency.
- Local email outbox adapter for development.
- TOTP 2FA uses standard authenticator apps (no SMS provider).

## What may have external limits/costs (owner-controlled)
- **Google OAuth:** creating a Google Cloud project/OAuth consent is free for basic use, but Google policies, quotas, consent-screen review requirements, and availability can change. NOVA does not control this.
- **SMTP email delivery:** sending real emails requires an owner-configured mail provider/server. Some providers have free tiers/limits; others may cost money. NOVA does not auto-select or bill.
- **Hosting/domain/HTTPS:** running publicly may require hosting/domain costs depending on owner choice. Local use can be free.
- **Phone storage/compute:** local backups and media (future phases) consume device storage.

## No hidden paid services
- No payment method collection.
- No automatic cloud subscription.
- No paid API required for Phase 2 tests (Google OAuth tests are mocked).

## Honest production note
Production email delivery and public hosting are not "unlimited and free" by default. Configure and verify them explicitly.
