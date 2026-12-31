from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .fingerprint import changed_deps
from .ledger import load_ledger
from .manifest import load_manifest
from .project import LEDGER_REL, MANIFEST_NAME, find_root
from .state import BLOCK_STATES, capability_state


@dataclass
class GateDecision:
    block: bool
    reason: str | None = None  # shown to Claude when block is True
    note: str | None = None  # non-blocking additionalContext


def resolve_root(payload: dict) -> Path | None:
    cwd = payload.get("cwd")
    if cwd:
        r = find_root(Path(cwd))
        if r:
            return r
    tp = payload.get("transcript_path")
    if tp:
        r = find_root(Path(tp).parent)
        if r:
            return r
    return None


# How many lines of a recorded failure to echo into the block message. The full
# snippet lives in the ledger; the gate shows just enough to fix without re-running.
DETAIL_LINES = 20
# Cap how many changed deps to name inline before summarizing the rest.
CHANGED_DEPS_SHOWN = 8


def _changed_dep_line(cap, entry, root) -> list:
    """Name the dep(s) that drifted since the last proof, for a code-stale cap."""
    changed = changed_deps(cap, getattr(entry, "files", None), root)
    if not changed:
        return []
    shown = ", ".join(changed[:CHANGED_DEPS_SHOWN])
    if len(changed) > CHANGED_DEPS_SHOWN:
        shown += f" (+{len(changed) - CHANGED_DEPS_SHOWN} more)"
    return [f"      changed since last proof: {shown}"]


def _detail_lines(entry) -> list:
    """The tail of a recorded fail/error detail, indented for the block message."""
    if entry is None or not getattr(entry, "detail", None):
        return []
    tail = entry.detail.splitlines()[-DETAIL_LINES:]
    out = ["    last failure:"]
    out.extend(f"      {ln}" for ln in tail)
    return out


def decide(payload: dict, now: datetime) -> GateDecision:
    # WGP policy: do NOT allow-after-one-block while capabilities are still
    # failing. Claude Code sets stop_hook_active on the retry; we keep blocking
    # so agents must re-prove or PR-scope a waiver instead of forcing Stop.
    # (Upstream returns allow here; we deliberately diverge.)
    _ = payload.get("stop_hook_active")

    root = resolve_root(payload)
    if root is None:
        return GateDecision(block=False)

    caps = load_manifest(root / MANIFEST_NAME)
    ledger = load_ledger(root / LEDGER_REL)

    blocking: list[tuple] = []  # (cap, state, entry)
    expired: list = []  # cap
    live_notes: list = []
    for cap in caps:
        entry = ledger.get(cap.id)
        state = capability_state(cap, entry, root, now)
        # Network-dependent live checks belong in CI / post-deploy smoke — the
        # local Stop hook must not brick agents in a sandbox without egress.
        if cap.tier == "live" and state in BLOCK_STATES | {"time-expired"}:
            live_notes.append(cap.id)
            continue
        if state in BLOCK_STATES:
            blocking.append((cap, state, entry))
        elif state == "time-expired":
            expired.append(cap)

    notes: list[str] = []
    if expired:
        ids = ", ".join(c.id for c in expired)
        notes.append(f"live capability time-expired (re-verify when convenient): {ids}")
    if live_notes:
        notes.append(
            "live capabilities are deferred to CI/post-deploy "
            f"(not enforced in-sandbox): {', '.join(live_notes)}"
        )
    note = " | ".join(notes) if notes else None

    if not blocking:
        return GateDecision(block=False, note=note)

    lines = ["✗ Capabilities not proven & fresh — resolve before finishing:"]
    for cap, state, entry in blocking:
        lines.append(f"  • {cap.id} [{state}]: {cap.then}")
        if state == "code-stale":
            lines.extend(_changed_dep_line(cap, entry, root))
        lines.extend(_detail_lines(entry))
    if note:
        lines.append(f"  (note) {note}")
    lines.append("Re-prove:  python -m caps verify --stale")
    lines.append("Or run:    ./scripts/verify")
    lines.append(
        "Full status: python -m caps status   ·   "
        'PR-scoped waiver only: python -m caps ack <id> --reason "..."'
    )
    return GateDecision(block=True, reason="\n".join(lines), note=note)
