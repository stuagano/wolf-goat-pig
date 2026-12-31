---
name: verify
description: >-
  Run the production-quality verify gate before opening or updating a PR.
  Use whenever you are about to `gh pr create`, push a branch for review, claim
  a bug/feature is done, or see failing CI on the `verify` workflow. Also use
  when capabilities are stale/unproven or the Stop hook blocks on caps.
---

# verify — prove the PR before you open it

Green PRs in this repo are expected to auto-merge without the owner reading
them. That only works if **you** run the same gate CI runs, fix failures, and
do **not** waive your way around them.

## Required before `gh pr create` / pushing a ready PR

```bash
./scripts/verify
# equivalent: make verify
```

This mirrors CI:

1. Frontend: `check:lockfile`, `typecheck`, vitest, production build
2. Backend: ruff + format check, OpenAPI `--check`, pytest (Postgres when available)
3. Re-proves every **cheap** capability (`scripts/verify-caps-cheap.py`) — does **not** trust the committed ledger. If disposable Postgres is missing, `completed-correction-postgres-readback` is PR-waived and remains unproven locally; CI re-proves it.
4. `caps status --check` (live/network caps deferred to CI)
5. Boots backend + **built** frontend and runs a Playwright read-after-write
6. Writes `.ctk/verify-reports/<sha>.{json,md}`

If anything fails: **fix it**. Re-run `./scripts/verify`. Do not open the PR red.

## Capabilities

```bash
PYTHONPATH=.ctk python3 -m caps status
PYTHONPATH=.ctk python3 -m caps verify --stale
PYTHONPATH=.ctk python3 -m caps doctor --settings .claude/settings.json
```

- Prefer re-proving over waiving.
- Waivers are **PR-scoped** (current branch **or** SHA must still match), require a real `--reason`, and are printed in the CI job summary. A new commit on the same PR branch keeps the waiver active.
- Ban reasons like "this diff doesn't touch it" — the tool rejects them.
- **Live** (network/production) caps are enforced in the `live-caps` CI job / post-deploy smoke, not in the local sandbox Stop hook.

## Do not

- Self-grant blanket waivers to silence the Stop hook
- Claim done because unit tests passed if `./scripts/verify` was not run
- Enable auto-merge on PRs that change the verify gate itself — the owner reviews those
