# M2-R1 — Remote Linux (GitHub Actions) Verification Plan

**Status: PLAN ONLY — not executed.** No workflow file was created, no workflow run was started, no push/commit, no billing change, no Cloudflare login/D1/deployment.

## 1. Read-only findings (2026-12-18)

- Repository `sufyanpardesi/nova-ai-studios`: **private** (confirmed via `gh api repos/...`, field `"private": true`). It must remain private; publicizing or moving source to another account/repository is out of scope.
- `gh` is authenticated as the owner, but the token scopes are `gist`, `read:org`, `repo`. It has **no billing scope**.
  - `gh api user` → `plan: null` (plan not exposed to this token).
  - `GET /user/billing/actions` → **404 Not Found** (billing usage not readable with current token).
  - Existing Actions runs: **0**. No `.github/workflows` directory exists in the working tree.
- Official GitHub billing docs (2026):
  - Standard GitHub-hosted runners are free/unlimited for **public** repositories. For **private** repositories their cost draws from the account's monthly included compute usage.
  - Included compute usage: GitHub Free **$12/month**, Pro/Team **$18/month**, Enterprise Cloud **$300/month**. Standard Linux x64 (`ubuntu-latest`) costs **$0.006/minute**, so $12 ≈ 2000 minutes.
  - Artifact storage: 500 MB on Free; cache storage 10 GB per repository.
  - If there is no valid payment method, usage is blocked once included usage is exhausted; larger runners require a payment method and are excluded from this plan.
- **Conclusion:** Billing Safety cannot be fully confirmed from this environment. Owner confirmation of the account plan/budget is required before any run.

## 2. Proposed workflow (manual-only, not created yet)

File to be created after approval: `.github/workflows/m2-runtime-verify.yml`.

```yaml
name: M2 Runtime Verify (manual)
on: workflow_dispatch
permissions:
  contents: read
jobs:
  verify:
    runs-on: ubuntu-latest
    timeout-minutes: 25
    env:
      NOVA_PUBLIC_BASE_URL: http://127.0.0.1:8787
      NOVA_COOKIE_SECURE: "0"
      NOVA_SECRET_KEY: m2-fake-secret-not-a-real-key-0123456789abcdef
      NOVA_WORKER_DATA_DIR: ${{ runner.temp }}/nova-fake-data
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 1
      - name: Guard - no real data in checkout
        run: |
          test ! -e data -a ! -e secret_key -a ! -e data/backups \
            -a ! -e data/outbox || { echo "real data present"; exit 1; }
          ! find . -maxdepth 2 -name '.env*' | grep -q . || { echo "env file present"; exit 1; }
      - uses: actions/setup-python@v6
        with:
          python-version: "3.14"
      - uses: actions/setup-node@v4
        with:
          node-version: "22.19.0"
      - uses: astral-sh/setup-uv@v6
        with:
          version: "0.13.9"
      - name: Wrangler (official, project-local via npx)
        run: npx --yes wrangler@4.176.0 --version
      - name: Portable lock on Linux
        run: |
          uv lock --index-url https://pypi.org/simple
          ! grep -q 'registry = ".wheels"' uv.lock
      - name: Stage clean source (fake data only)
        run: |
          mkdir -p "$RUNNER_TEMP/nova-stage"
          rsync -a --exclude data --exclude .git --exclude .github \
            --exclude .venv --exclude .tools --exclude .wheels \
            --exclude requirements.txt --exclude '.env*' \
            --exclude __pycache__ ./ "$RUNNER_TEMP/nova-stage/"
          mkdir -p "$NOVA_WORKER_DATA_DIR"
      - name: Install project-local dependencies
        working-directory: ${{ runner.temp }}/nova-stage
        run: |
          uv venv .venv
          uv pip install -r requirements.lock.txt
          uv pip install -r <(uv pip compile pyproject.toml -o -)
      - name: pywrangler sync
        working-directory: ${{ runner.temp }}/nova-stage
        run: uv run pywrangler sync
      - name: Bundle assertions
        working-directory: ${{ runner.temp }}/nova-stage
        run: |
          test -d python_modules
          test -d nova/templates && test -d nova/static && test -f nova/schema.sql
          test -f worker/entry.py
      - name: Local Worker runtime + endpoint checks
        working-directory: ${{ runner.temp }}/nova-stage
        run: |
          uv run pywrangler dev --local --port 8787 > "$RUNNER_TEMP/worker.log" 2>&1 &
          for i in $(seq 1 60); do
            curl -fsS http://127.0.0.1:8787/healthz && break
            sleep 2
          done
          curl -fsS http://127.0.0.1:8787/ | grep -q '/static/'
          curl -fsS http://127.0.0.1:8787/static/css/app.css
          curl -fsS http://127.0.0.1:8787/static/js/app.js
          ! grep -q 'm2-fake-secret' "$RUNNER_TEMP/worker.log"
      - name: Cleanup
        if: always()
        run: pkill -f 'pywrangler dev' || true
```

Notes on the proposal:
- `workflow_dispatch` only: **no `push`, `pull_request`, schedule, or deployment triggers**.
- Only `contents: read`; no `secrets.*` references. All values are fakes.
- `requirements.txt` is excluded from the staged build because `pywrangler sync` refuses projects containing it; the real file is never edited.
- `uv.lock` is regenerated on Linux with the public PyPI index (Linux DNS works) so the resulting lock has registry sources instead of local `.wheels/` paths.
- No artifact uploads are planned (stays within the 500 MB allowance). No larger runners, no self-hosted runners, no Cloudflare login, no D1, no deploy.

## 3. Files that would be created after approval

1. `.github/workflows/m2-runtime-verify.yml` — the manual-only workflow above.
2. `docs/M2_R1_RUNTIME_RESULTS.md` — results captured after an authorised run (optional).
3. Runner-temporary files only (`$RUNNER_TEMP/nova-stage`, fake DB, logs); nothing written into the repository by the run.

No changes to `requirements.txt`, `nova/**`, `worker/entry.py`, `wrangler.jsonc`, `pyproject.toml` source logic, or any real data.

## 4. Estimated cost (owner decision)

- One run: ~15–25 minutes on standard Linux x64 → **$0.09–$0.15** (15–25 × $0.006), deducted from the monthly included compute usage.
- On a GitHub Free account: $12 included ≈ 2000 such minutes; this single run is well within it. On Pro/Team: $18 ≈ 3000 minutes.
- No payment method is added or changed; no larger runners; no artifact/cache charges expected.
- Because the repository is **private**, this usage is *not* free/unlimited — it consumes included compute. Owner must confirm the plan and remaining balance before a run is authorised.

## 5. Remaining blockers

1. **Billing/plan confirmation** — not verifiable with the current token (`plan: null`, billing API 404).
2. **Separate owner approval** required to create the workflow file and to start any run.
3. Portable `uv.lock` regeneration and `pywrangler sync` success are still unverified (they are the purpose of the remote run).
4. Templates/static/schema bundle inclusion and runtime endpoints remain unverified until the run happens.
5. `requirements.txt` staging exclusion is a proposed build-time workaround only; no source change is made locally.

## 6. Safety summary

Repository stays private; no source moved; no real database, secret, backup or outbox included; no Cloudflare login/API/D1/deployment/billing; no git commit/push; no workflow run; no billing or payment changes. This document is a plan, not evidence of a successful remote build.
