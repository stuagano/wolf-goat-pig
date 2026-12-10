"""Pick one foursome from a date and group, and the course key its discussion uses."""

from __future__ import annotations

from typing import Any

from .round_identity import course_name


def foursome_players(candidates: list[Any], location: str) -> list[Any] | None:
    """Players for this date and group.

    One course is the round even when the requested location is missing, blank,
    or a different string. Two courses need a request that names one of them.
    """
    buckets: dict[str, list[Any]] = {}
    for row in candidates:
        buckets.setdefault(course_name(getattr(row, "location", None) or ""), []).append(row)
    if len(buckets) == 1:
        return next(iter(buckets.values()))
    wanted = course_name(location)
    if wanted and wanted in buckets:
        return buckets[wanted]
    return None


def course_keys(players: list[Any]) -> set[str]:
    return {course_name(getattr(row, "location", None) or "") for row in players}


def discussion_location(players: list[Any], requested: str) -> str:
    """New notes keep the course string already stored on the round."""
    stored = next(
        ((getattr(row, "location", None) or "") for row in players if (getattr(row, "location", None) or "").strip()),
        "",
    )
    if stored:
        return stored
    return requested or ""


def shown_location(players: list[Any], requested: str) -> str:
    stored = discussion_location(players, requested)
    requested = requested or ""
    if requested and course_name(requested) == course_name(stored):
        return requested
    return stored
