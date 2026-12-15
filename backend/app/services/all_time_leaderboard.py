"""All-time leaderboard across every archived season plus the current one.

Rounds come from ``labeled_rounds``: the nine archived workbooks plus the live
sheet and app rounds, alias-resolved, with workbook rows a canonical read
already counts dropped (``career_source_rounds``), so a season that exists in
both the archive and the live data is never counted twice. Nicknames merged by
``ARCHIVE_NAME_ALIASES`` roll up to one identity; bare Bill, Paul, Bob, Jeff,
Scott, and X keep their own identity because the aliases never link them.

Titles: a completed season's title goes to whoever banked the most quarters
that season, and a tie shares it — the same rule as the profile season card.
The in-progress current season (``bounds.label``) has a leader, not a
champion, so it never awards a title.
"""

from __future__ import annotations

from typing import Any

from .season_card import _accumulate, _leaders, _name_index, _season_order, labeled_rounds

# The old workbooks' running guest subtotal, never a player. The archive and
# the importer already drop it; this guard keeps it out of any future import.
_SUBTOTAL_NAMES = {"pigeons"}


def leaderboard_from_labeled(
    labeled: list[tuple[str | None, Any]],
    current_label: str,
    *,
    min_games: int = 10,
    index: dict[str, int] | None = None,
) -> dict[str, Any]:
    """One row per player identity, sorted by all-time total quarters.

    ``min_games`` hides one-off guests; 0 shows everyone. ``hidden_count`` is
    the number of players the filter dropped.
    """
    totals = _accumulate(labeled, index)
    leaders = _leaders(labeled, index)

    titles: dict[tuple, list[str]] = {}
    for season, tallies in leaders.items():
        if season == current_label:
            continue  # the open season's leader is a lead, not a title
        for tally in tallies:
            key = ("id", tally.player_id) if tally.player_id is not None else ("name", tally.display_name().casefold())
            titles.setdefault(key, []).append(season)

    players: dict[tuple, dict[str, Any]] = {}
    for season, bucket in totals.items():
        for key, tally in bucket.items():
            if tally.display_name().strip().casefold() in _SUBTOTAL_NAMES:
                continue
            season_total = sum(tally.scores)
            row = players.setdefault(
                key,
                {"names": {}, "player_id": tally.player_id, "total": 0.0, "games": 0, "seasons": set(), "best": None},
            )
            if tally.player_id is not None:
                row["player_id"] = tally.player_id
            row["total"] += season_total
            row["games"] += len(tally.scores)
            row["seasons"].add(season)
            for name, count in tally.names.items():
                row["names"][name] = row["names"].get(name, 0) + count
            if row["best"] is None or season_total > row["best"][1]:
                row["best"] = (season, season_total)

    entries: list[dict[str, Any]] = []
    hidden = 0
    for key, row in players.items():
        if row["games"] < min_games:
            hidden += 1
            continue
        member = max(row["names"], key=lambda name: (row["names"][name], len(name)))
        season, best_total = row["best"]
        entries.append(
            {
                "member": member,
                "player_id": row["player_id"],
                "total_quarters": row["total"],
                "games_played": row["games"],
                # Precise ratio. Clients round the displayed average once.
                "average_per_game": row["total"] / row["games"],
                "seasons_played": len(row["seasons"]),
                "titles": sorted(titles.get(key, [])),
                "best_season": {"season": season, "quarters": best_total},
            }
        )
    entries.sort(key=lambda entry: (-entry["total_quarters"], entry["member"].casefold()))
    for rank, entry in enumerate(entries, 1):
        entry["rank"] = rank

    return {
        "min_games": min_games,
        "hidden_count": hidden,
        "current_season": current_label,
        "seasons_covered": _season_order(set(totals), current_label),
        "players": entries,
    }


def all_time_leaderboard(service: Any, *, min_games: int = 10) -> dict[str, Any]:
    """All-time standings for a live data service."""
    labeled, bounds = labeled_rounds(service)
    return leaderboard_from_labeled(labeled, bounds.label, min_games=min_games, index=_name_index(service))
