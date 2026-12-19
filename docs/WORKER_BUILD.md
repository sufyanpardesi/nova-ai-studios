# Cloudflare Worker Build Preparation (M1 preparation only)

Scope: **preparation only**. No runtime test, no Wrangler login, no D1, no deployment.

## Toolchain (project-local, free, official sources)

- Python 3.14.10 (system interpreter; unchanged) → project-local `.venv/`.
- `uv` 0.13.9 — official Astral standalone musl `aarch64` binary in `.tools/`, plus the official `uv` Python package installed into `.venv` from its verified wheel. Reason: `pip install uv` cannot build on Android (`maturin`: `aarch64-unknown-linux-android` rustc target unsupported), and uv's own DNS resolver fails on Android (`getaddrinfo` EAGAIN).
- `pywrangler` CLI — provided by the official `workers-py==1.17.10` package (entry point `pywrangler = pywrangler.cli:app`), available at `.venv/bin/pywrangler`. The PyPI package literally named `pywrangler` is an unrelated data-cleaning project and is **not** used.
- Dependencies are declared in `pyproject.toml`; exact pins are in `uv.lock` (resolved offline against `.wheels/`) and `requirements.lock.txt` (registry-neutral pip freeze).

## Declared dependencies

- Runtime: `flask==3.1.3` (same pin as the untouched `requirements.txt`).
- Worker dev group (per current Cloudflare docs): `workers-py==1.17.10`, `workers-runtime-sdk==1.9.7`.
- Transitive (see `requirements.lock.txt`): click, pyjson5, pyodide-cli, pyodide-py, rich, uv, werkzeug, jinja2, markupsafe, itsdangerous, blinker, markdown-it-py, pygments, mdurl.
- All are free/open-source; no paid package, subscription, billing or credit card is involved.

## Official Cloudflare build flow (documented, not executed)

Per the current docs the flow is `uv run pywrangler dev` locally and `uv run pywrangler deploy` for deployment, with `pywrangler sync` vendoring packages into `src/vendor`. Other commands are proxied to Wrangler via `npx --yes wrangler` — that npm step has **not** been run and needs separate approval.

## Configuration review (no runtime logic changed)

- `wrangler.jsonc`: `main = worker/entry.py`, `compatibility_date = 2026-12-18`, `compatibility_flags = ["python_workers"]`; `vars` contain only a placeholder `NOVA_PUBLIC_BASE_URL` and `NOVA_COOKIE_SECURE = "1"`; **no D1 binding and no secret value** are present. Its `$schema` points to `./node_modules/wrangler/config-schema.json`, which does not exist locally (editor-only, harmless).
- `worker/entry.py`: imports `env`/`wsgi` from `workers`, builds the Flask app via `create_app`, and sets `Default = wsgi.entrypoint(app)` only inside a real Worker; offline it leaves `app`/`Default` as `None`. Runtime logic unchanged.
- `nova/__init__.py`: app factory uses `template_folder="templates"` and `static_folder="static"` relative to the `nova` package; unchanged.

## Packaging requirements to verify in B2 (not yet verified)

- `nova/templates/**` and `nova/static/**` are non-Python files inside the `nova` package. They must be present in the bundle for `render_template` and `/static/*` to keep working; Flask currently serves static assets itself (Static Assets migration belongs to a later phase per `wrangler.jsonc`).
- `nova/schema.sql` is read by `init_db()` for the ephemeral local/Worker database. It is a runtime data file, not a build-time dependency; no D1 migration or import is performed.
- Verification that `pywrangler sync` actually includes these files is deferred to B2 testing.

## Local-only notes

- `.tools/`, `.wheels/` and `.venv/` are local and git-ignored; `uv.lock` and `requirements.lock.txt` are plain text for review/commit later (no commit made).
- The local application remains usable with `python run.py` / system Python; nothing in `nova/` was changed.
