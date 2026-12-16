"""Diagnose zero-sum imbalances on scorecard running totals.

Never mutates running totals — only produces human-readable flags.
"""

from __future__ import annotations

from typing import Any

_TOL = 0.5


def signed_cell_value(entry: dict[str, Any] | None) -> float | None:
    """Signed running total. Works for ground-truth (abs + is_circled) and shaped (already negative)."""
    if entry is None:
        return None
    raw = entry.get("value")
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if entry.get("is_circled"):
        return -abs(value)
    return value


def _as_number(value: float) -> int | float:
    rounded = round(value)
    if abs(value - rounded) < 1e-9:
        return int(rounded)
    return value


def _format_plain(value: float) -> str:
    n = _as_number(value)
    if n < 0:
        return f"circled {abs(n)}"
    if n > 0:
        return f"+{n}"
    return "0"


def _format_raw(value: float) -> str:
    """Compact number for 'went from A to B' wording."""
    return str(_as_number(value))


def _player_name(players: list[dict[str, Any]], index: int) -> str:
    if 0 <= index < len(players):
        name = players[index].get("name")
        if name:
            return str(name)
    return f"Player {index + 1}"


def build_zero_sum_flags(
    players: list[dict[str, Any]],
    running_totals: list[dict[str, Any]],
    *,
    min_hole: int = 1,
    max_hole: int = 18,
) -> list[dict[str, Any]]:
    """Return per-hole flags for imbalances. Carried-forward imbalance is reported once."""
    n = len(players)
    if n == 0:
        return []

    cells: dict[tuple[int, int], dict[str, Any]] = {}
    for entry in running_totals:
        try:
            pi = int(entry["player_index"])
            hole = int(entry["hole"])
        except (KeyError, TypeError, ValueError):
            continue
        cells[(pi, hole)] = entry

    prev = [0.0] * n
    flags: list[dict[str, Any]] = []

    for hole in range(min_hole, max_hole + 1):
        present: list[float | None] = []
        for pi in range(n):
            present.append(signed_cell_value(cells.get((pi, hole))))

        if all(v is None for v in present):
            # Entire column blank = carry-over; leave prev unchanged.
            continue

        resolved: list[float] = []
        deltas: list[float] = []
        for pi in range(n):
            val = present[pi] if present[pi] is not None else prev[pi]
            resolved.append(float(val))
            deltas.append(float(val) - prev[pi])

        off_by = sum(deltas)
        if abs(off_by) <= _TOL:
            prev = resolved
            continue

        missing = [pi for pi, v in enumerate(present) if v is None]
        candidates: list[dict[str, Any]] = []

        # 1) Sign flip (prefer when it applies)
        for pi in range(n):
            if present[pi] is None:
                continue
            flipped = -present[pi]
            new_delta = flipped - prev[pi]
            new_off = off_by - deltas[pi] + new_delta
            if abs(new_off) > _TOL:
                continue
            name = _player_name(players, pi)
            missed_circle = present[pi] > 0  # positive as written → probably should be circled
            kind_word = "missed circle" if missed_circle else "extra circle"
            suggested = flipped
            candidates.append(
                {
                    "hole": hole,
                    "off_by": _as_number(off_by),
                    "kind": "sign_flip",
                    "player_index": pi,
                    "player_name": name,
                    "suggested_value": _as_number(suggested),
                    "suggested_is_circled": suggested < 0,
                    "priority": 0,
                    "message": (
                        f"Hole {hole} is off by {_format_plain(off_by)}. "
                        f"Probable {kind_word} on {name}: "
                        f"{_format_raw(present[pi])} may should be {_format_plain(suggested)}."
                    ),
                }
            )

        # 2) Blank single-player cell (others changed)
        if len(missing) == 1:
            pi = missing[0]
            suggested = prev[pi] - off_by
            name = _player_name(players, pi)
            candidates.append(
                {
                    "hole": hole,
                    "off_by": _as_number(off_by),
                    "kind": "blank_cell",
                    "player_index": pi,
                    "player_name": name,
                    "suggested_value": _as_number(suggested),
                    "suggested_is_circled": suggested < 0,
                    "priority": 1,
                    "message": (
                        f"Hole {hole}: {name} is blank while other players changed. "
                        f"Suggested value {_format_plain(suggested)} to balance."
                    ),
                }
            )
        elif len(missing) > 1:
            names = ", ".join(_player_name(players, pi) for pi in missing)
            candidates.append(
                {
                    "hole": hole,
                    "off_by": _as_number(off_by),
                    "kind": "blank_cell",
                    "player_index": missing[0],
                    "player_name": _player_name(players, missing[0]),
                    "suggested_value": None,
                    "suggested_is_circled": None,
                    "priority": 1,
                    "message": (
                        f"Hole {hole} is off by {_format_plain(off_by)}. "
                        f"Blank for: {names}."
                    ),
                }
            )

        # 3) Single-player value correction (prefer players who changed)
        if not missing:
            changers = [pi for pi in range(n) if abs(deltas[pi]) > _TOL]
            targets = changers or list(range(n))
            for pi in targets:
                if present[pi] is None:
                    continue
                suggested = present[pi] - off_by
                name = _player_name(players, pi)
                priority = 2 if pi in changers else 3
                candidates.append(
                    {
                        "hole": hole,
                        "off_by": _as_number(off_by),
                        "kind": "single_player",
                        "player_index": pi,
                        "player_name": name,
                        "suggested_value": _as_number(suggested),
                        "suggested_is_circled": suggested < 0,
                        "priority": priority,
                        "message": (
                            f"Hole {hole} is off by {_format_plain(off_by)}. "
                            f"{name} went from {_format_raw(prev[pi])} to {_format_raw(present[pi])}; "
                            f"check it, it may should be {_format_raw(suggested)}."
                        ),
                    }
                )

        # 4) Generic fallback
        if not candidates:
            changed_names = [
                _player_name(players, pi)
                for pi in range(n)
                if abs(deltas[pi]) > _TOL and present[pi] is not None
            ]
            who = ", ".join(changed_names) if changed_names else "no single player"
            candidates.append(
                {
                    "hole": hole,
                    "off_by": _as_number(off_by),
                    "kind": "unexplained",
                    "player_index": None,
                    "player_name": None,
                    "suggested_value": None,
                    "suggested_is_circled": None,
                    "priority": 9,
                    "message": (
                        f"Hole {hole} is off by {_format_plain(off_by)}. "
                        f"Players who changed: {who}."
                    ),
                }
            )

        candidates.sort(key=lambda c: (c["priority"], abs(c.get("off_by") or 0)))
        # Drop internal priority before emitting; keep best-first order.
        for c in candidates:
            c.pop("priority", None)
            flags.append(c)

        prev = resolved

    return flags
