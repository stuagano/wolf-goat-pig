from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .gitinfo import current_branch, current_sha
from .ledger import LedgerEntry


class FreshnessError(Exception):
    """Raised on an unparseable freshness/duration value."""


def parse_iso(s: str) -> datetime:
    """Parse an ISO-8601 timestamp, coercing naive values to UTC so comparisons
    against an aware `now` never raise."""
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}


def parse_duration(s: str) -> timedelta:
    m = re.fullmatch(r"\s*(\d+)\s*([smhd])\s*", s)
    if not m:
        raise FreshnessError(f"bad duration {s!r}; expected forms like '24h', '30m', '2d'")
    return timedelta(**{_UNITS[m.group(2)]: int(m.group(1))})


def waiver_scope_valid(waiver: dict, root: str | Path | None = None) -> bool:
    """Waivers are PR-scoped: they must name a non-empty reason and bind to the
    current branch and/or commit SHA. A waiver that doesn't match this checkout
    is treated as expired so agents can't carry "diff doesn't touch it" acks
    across PRs."""
    if not isinstance(waiver, dict):
        return False
    reason = (waiver.get("reason") or "").strip()
    if not reason:
        return False
    sha = waiver.get("sha")
    branch = waiver.get("branch")
    if not sha and not branch:
        # Legacy time-only waivers are no longer valid.
        return False
    # PR-scoped: either the branch or the SHA must still match. Agents amend
    # commits on the same PR branch; requiring both would invalidate every push.
    matched = False
    if sha:
        head = current_sha(root)
        if head and (head == sha or head.startswith(sha) or sha.startswith(head[:8])):
            matched = True
    if branch:
        head_branch = current_branch(root)
        if head_branch and head_branch == branch:
            matched = True
    return matched


def waiver_active(
    entry: LedgerEntry | None,
    now: datetime,
    root: str | Path | None = None,
) -> bool:
    if entry is None or not entry.waiver:
        return False
    if now >= parse_iso(entry.waiver["until"]):
        return False
    return waiver_scope_valid(entry.waiver, root)
