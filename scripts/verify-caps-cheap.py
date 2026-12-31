#!/usr/bin/env python3
"""Re-prove every cheap (non-live) capability. Does not trust the committed ledger.

When disposable Postgres is unavailable, Postgres-gated caps are PR-scope waived
(not silently proven) so CI with Postgres can re-prove them for real.
"""

from __future__ import annotations

import os
import socket
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".ctk"))

from caps.fingerprint import FILE_MAP_LIMIT, file_fingerprints, fingerprint  # noqa: E402
from caps.gitinfo import current_branch, current_sha  # noqa: E402
from caps.ledger import LedgerEntry, load_ledger, save_ledger  # noqa: E402
from caps.manifest import load_manifest  # noqa: E402
from caps.project import LEDGER_REL, MANIFEST_NAME, find_root  # noqa: E402
from caps.runner import run_capability  # noqa: E402

POSTGRES_MARKERS = (
    "SCORE_SAVE_REQUIRE_POSTGRES",
    "test_score_save_postgres",
    "ROUND_IDENTITY_TEST_DATABASE_URL",
)


def have_postgres() -> bool:
    host = os.environ.get("VERIFY_PG_HOST", "127.0.0.1")
    port = int(os.environ.get("VERIFY_PG_PORT", "5432"))
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def needs_postgres(cap) -> bool:
    target = cap.check_target or ""
    return any(m in target for m in POSTGRES_MARKERS)


def _code_proof(cap, root):
    fmap = None
    fp = None
    if cap.freshness == "code":
        fp = fingerprint(cap, root)
        fmap = file_fingerprints(cap, root)
        if len(fmap) > FILE_MAP_LIMIT:
            fmap = None
    return fp, fmap


def main() -> int:
    root = find_root(ROOT) or ROOT
    caps = [c for c in load_manifest(root / MANIFEST_NAME) if c.tier != "live"]
    now = datetime.now(UTC)
    pg = have_postgres()
    sha = current_sha(root)
    branch = current_branch(root)
    rc = 0
    updated: dict[str, LedgerEntry] = {}

    for cap in caps:
        if needs_postgres(cap) and not pg:
            reason = (
                "No disposable Postgres on 127.0.0.1:5432 in this environment; "
                "CI verify job re-proves this capability against Postgres"
            )
            until = (now + timedelta(days=2)).isoformat()
            waiver = {"reason": reason, "until": until}
            if sha:
                waiver["sha"] = sha
            if branch:
                waiver["branch"] = branch
            updated[cap.id] = LedgerEntry(
                result="waived",
                at=now.isoformat(),
                tier=cap.tier,
                fingerprint=None,
                waiver=waiver,
            )
            print(f"{cap.id}: waived (no local Postgres) [{branch or sha}]", flush=True)
            continue

        print(f"— verifying {cap.id}", flush=True)
        before_fp, before_fmap = _code_proof(cap, root)
        result, detail, duration = run_capability(cap, root)
        after_fp, after_fmap = _code_proof(cap, root)
        if cap.freshness == "code" and (before_fp != after_fp or before_fmap != after_fmap):
            result = "fail"
            detail = (
                (detail or "")
                + "\nsource changed while the capability check was running; re-prove"
            ).strip()
        updated[cap.id] = LedgerEntry(
            result=result,
            at=now.isoformat(),
            tier=cap.tier,
            fingerprint=before_fp if result == "pass" else after_fp,
            waiver=None,
            detail=detail if result != "pass" else None,
            files=before_fmap if result == "pass" else after_fmap,
            duration=round(duration, 3),
        )
        print(f"{cap.id}: {result} ({duration:.2f}s)", flush=True)
        if result != "pass":
            rc = 1
            if detail:
                print(detail[-2000:], file=sys.stderr, flush=True)

    # Reload and merge so concurrent live proofs / acks are not clobbered.
    ledger = load_ledger(root / LEDGER_REL)
    ledger.update(updated)
    save_ledger(root / LEDGER_REL, ledger)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
