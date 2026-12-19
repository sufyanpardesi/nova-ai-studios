# D1 Migration Readiness — audit checklist (no migration performed)

Current state: the local Flask application keeps using its own SQLite database (`data/nova.db`, WAL, foreign keys, schema v3, 25 tables, verified backups). The M1 Worker uses a separate **file-backed SQLite database in an ephemeral directory** with no D1 binding. No database was created, migrated, imported, modified or deleted for D1.

## Area-by-area compatibility review

| Area | Current implementation | D1 consideration |
| --- | --- | --- |
| Sessions | `sessions` table, signed cookies, TTL/idle expiry, server-side revocation | Needs a durable D1-backed session store; secure cookies must stay on. Ephemeral Worker storage cannot keep sessions. |
| CSRF | Token stored in Flask session (`session["csrf"]`), validated on state-changing requests | Logic can stay, but only if the session store is durable (D1). No CSRF logic was changed. |
| Database queries | Synchronous `sqlite3` via `get_db()`, `query_one/query_all/execute()`; `sqlite3.Row` rows | D1 is exposed through a binding/JS API; a Python adapter or sync bridge is required. Query semantics and row conversion need review. |
| Transactions | `BEGIN IMMEDIATE`, explicit `commit`/`rollback` in migrations; `execute()` auto-commits | D1 transaction semantics differ from SQLite connections; batch/rollback behaviour must be re-verified before any migration. |
| Rate limiting | `RATE_LIMIT_BACKEND = "database"`, `rate_limit_events` table, DB-backed limiter | Needs durable writes; ephemeral Worker DB would reset limits on each isolate. |
| Audit logs | `audit_log` inserts via `db.audit()`; secrets are explicitly excluded | Writes must go to durable storage; redaction rules must be preserved. |
| Email | `EMAIL_BACKEND = "outbox"` writes files under `data/outbox`; optional SMTP | File outbox is incompatible with the ephemeral Worker filesystem; SMTP needs owner configuration. No real email is sent. |
| OAuth (Google / YouTube) | `oauth_states`, `youtube_connect_states`, PKCE/state/nonce, encrypted token fields, HTTPS redirect URIs | Requires durable state storage and a real token-encryption key; no credentials or keys are present in this repo. |
| Schema / migrations | `init_db()` uses `schema.sql`, `PRAGMA user_version`, online-backup + `integrity_check` before upgrading | `executescript`/PRAGMA-based local migration is not directly portable to D1; a separate, backup-first D1 migration plan is required. |

## What remains before any D1 work

1. Owner approval for a D1 binding and for the migration plan (none exists yet).
2. Design of a Python↔D1 adapter for the synchronous query layer, including transaction semantics.
3. Durable session/CSRF/rate-limit/audit storage decision.
4. Email strategy for the Worker (no file outbox).
5. Encryption-key and secret management for OAuth tokens.
6. Local Worker runtime verification (B2) before considering any storage change.
7. Verified backup before any migration; **no automatic data import or migration** is authorised.

The local application and the Worker remain separate; none of the above was executed during M1.3.
