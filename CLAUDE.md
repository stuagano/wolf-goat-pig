# Wolf Goat Pig

Golf wagering app with FastAPI backend and React frontend.

## Stack

- **Backend**: FastAPI + SQLAlchemy + PostgreSQL (Cloud Run + Cloud SQL on GCP)
- **Frontend**: React with hooks, JavaScript/JSX (Firebase Hosting on GCP)
- **Auth**: Auth0
- **Testing**: Jest (frontend), pytest (backend)

## Build & Test

```bash
# Frontend
cd frontend && npm run build
cd frontend && npx vitest run

# Backend env (one venv — `backend/venv`; do NOT use backend/.venv):
cd backend && python -m venv venv && source venv/bin/activate
pip install -r requirements.txt -r requirements-testing.txt

# Backend
cd backend && pytest

# Type checking
cd backend && mypy app          # advisory only (pre-existing errors)
cd frontend && npm run typecheck
```

## Definition of done — REQUIRED before every push

Pushing to main auto-deploys to GCP when `GCP_AUTO_DEPLOY=true`. Prefer the
unified gate (mirrors the `verify` workflow + re-proves cheap capabilities +
Playwright read-after-write):

```bash
./scripts/verify          # or: make verify
```

Prefer `./scripts/verify` over the split form. The split commands below do **not**
re-prove capabilities, run `caps status --check`, or execute the Playwright
read-after-write; they are only a fallback when you also run those extra steps.
The local gate must mirror CI **exactly** — a subset is not a gate. Run ALL of
these and check real exit codes (don't pipe away failures):

```bash
# Frontend changes (mirrors .github/workflows/frontend-ci.yml):
cd frontend && npm run check:lockfile && npm run typecheck && npx vitest run && npm run build
# ⚠️ check:lockfile — a local `npm install` behind the corp npm proxy writes the
#    proxy host into package-lock.json; CI can't reach it. Fix: `node scripts/check-lockfile-registry.cjs --fix`.
# ⚠️ typecheck is NOT optional — esbuild/vite tolerate syntax tsc rejects,
#    so "build passed" alone has shipped broken code before.

# Backend changes (mirrors .github/workflows/backend-ci.yml):
cd backend && ruff check app/ tests/ && ruff format --check app/ tests/ \
  && python scripts/export_openapi.py --check \
  && pytest tests/ --ignore=tests/manual --ignore=tests/_diagnostic
# If OpenAPI --check fails: ./scripts/sync_openapi.sh then commit both artifacts.
```

Editing rules that prevent past deploy failures:
- NEVER edit source files via shell heredocs/perl when the code contains `!`
  — zsh mangles it to `\!` silently. Use the Edit/Write tools, or a Python
  script written to a file first.
- After any sed/perl/python bulk edit, grep the file for the literal `\!`
  and re-run typecheck.

## Deployment

- Production is GCP: FastAPI → Cloud Run, SPA → Firebase Hosting, booking
  agent → Cloud Run (`wgp-booking`). Auto-deploys via `.github/workflows/deploy-gcp.yml`
  when `GCP_AUTO_DEPLOY=true` (see `deploy/gcp/README.md`).
- Vercel + Render are decommissioned leftovers — do not re-enable
  (`deploy/gcp/DECOMMISSION.md`).
- Local Docker setup via `docker-compose.yml`
- After backend deploys, verify:
  `curl https://wolf-goat-pig-api-i5v2shrpoa-uc.a.run.app/health`
  (`environment` must be `production`; junk Bearer token to `/players/me`
  should return 401, not 500)

## File Organization

- `backend/` - FastAPI application
- `frontend/` - React SPA
- `scripts/` - Deployment, development, diagnostics, and testing scripts

## Code Style

- Modular design: files under 500 lines
- Never hardcode secrets
- No `console.log` in production code
- Separate concerns with clean architecture

## Worktrees

Keep this checkout on `main`. Do feature work in a git worktree under
`.worktrees/` (gitignored):

```bash
git worktree add -b <branch> .worktrees/<task> origin/main
```

Commit and open the PR from inside the worktree; push the branch first.
When the PR is open and the worktree is clean (no uncommitted or unpushed
work), remove it with `git worktree remove .worktrees/<task>`.
