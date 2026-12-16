"""One player's career page: totals, season trend, streaks, and extreme games.

Same round pipeline as the all-time leaderboard and rivalries:
``labeled_rounds`` pairs every scored round with its season, alias-resolved,
with workbook rows a canonical read already counts dropped, so a game is
never counted twice. Archive nicknames roll up through
``ARCHIVE_NAME_ALIASES``; bare Bill, Paul, Bob, Jeff, Scott, and X keep their
own identity. Career totals come from ``_accumulate`` and ``_leaders``
exactly as the all-time leaderboard builds them, so the two always agree.

Streaks order the player's games chronologically (by date, then the game key
as a stable tiebreak) and ignore season boundaries: a run that spans two
seasons is still one run. A game is a win when the player finished positive
(quarters > 0), a loss when negative, and exactly 0 ends both kinds of run.
The current streak is the run the most recent game belongs to; a player
whose last game was even has no current streak.

Best and worst single games break ties toward the earliest date.
"""

from __future__ import annotations

from typing import Any

from .head_to_head import _SUBTOTAL_NAMES, _games_from_labeled, _resolve
from .season_card import _accumulate, _finish, _leaders, _name_index, _season_order, labeled_rounds


def _streaks(scores: list[float]) -> dict[str, Any]:
    """Longest win and loss runs plus the trailing run, per the module rules."""
    longest_win = 0
    longest_loss = 0
    current_type: str | None = None
    current_length = 0
    for score in scores:
        kind = "win" if score > 0 else "loss" if score < 0 else None
        if kind is None:
            current_type, current_length = None, 0
        elif kind == current_type:
            current_length += 1
        else:
            current_type, current_length = kind, 1
        if kind == "win":
            longest_win = max(longest_win, current_length)
        elif kind == "loss":
            longest_loss = max(longest_loss, current_length)
    return {
        "longest_win": longest_win,
        "longest_losing": longest_loss,
        "current_type": current_type,
        "current_length": current_length,
    }


def career_from_labeled(
    labeled: list[tuple[str | None, Any]],
    name: str,
    current_label: str,
    *,
    index: dict[str, int] | None = None,
) -> dict[str, Any] | None:
    """Career data for one player, or None when the name has no scored games."""
    games, directory = _games_from_labeled(labeled, index)
    key = _resolve(name, directory, index)
    if key is None:
        return None
    entry = directory[key]

    # Totals, titles, and season ranks: built like the all-time leaderboard.
    totals = _accumulate(labeled, index)
    leaders = _leaders(labeled, index)
    title_seasons: set[str] = set()
    for season, tallies in leaders.items():
        if season == current_label:
            continue  # the open season's leader is a lead, not a title
        for tally in tallies:
            leader_key = (
                ("id", tally.player_id) if tally.player_id is not None else ("name", tally.display_name().casefold())
            )
            if leader_key == key:
                title_seasons.add(season)

    seasons: list[dict[str, Any]] = []
    cumulative = 0.0
    total_quarters = 0.0
    games_played = 0
    best_season: dict[str, Any] | None = None
    for season in _season_order(set(totals), current_label):
        bucket = totals[season]
        tally = bucket.get(key)
        if tally is None:
            continue
        season_total = sum(tally.scores)
        season_games = len(tally.scores)
        # The guest subtotal is not a player and never counts toward the field.
        field = [
            sum(other.scores)
            for other in bucket.values()
            if other.display_name().strip().casefold() not in _SUBTOTAL_NAMES
        ]
        rank, tied = _finish(season_total, field)
        cumulative += season_total
        total_quarters += season_total
        games_played += season_games
        seasons.append(
            {
                "season": season,
                "games": season_games,
                "quarters": season_total,
                # Precise ratio. Clients round the displayed average once.
                "average": season_total / season_games,
                "rank": rank,
                "tied": tied,
                "field_size": len(field),
                "title": season in title_seasons,
                "cumulative_quarters": cumulative,
            }
        )
        # Ties go to the earliest season.
        if best_season is None or season_total > best_season["quarters"]:
            best_season = {"season": season, "quarters": season_total}

    # Streaks and extreme games need one score per game, in play order.
    mine = sorted(
        (
            (game.day, repr(game_key), game.season, game.scores[key])
            for game_key, game in games.items()
            if key in game.scores
        ),
        key=lambda row: (row[0], row[1]),
    )
    best_game = None
    worst_game = None
    if mine:
        # max/min keep the first extreme, and ``mine`` is chronological.
        best = max(mine, key=lambda row: row[3])
        best_game = {"quarters": best[3], "date": best[0] or None, "season": best[2]}
        worst = min(mine, key=lambda row: row[3])
        worst_game = {"quarters": worst[3], "date": worst[0] or None, "season": worst[2]}

    display = max(entry["names"], key=lambda n: (entry["names"][n], len(n)))
    return {
        "member": display,
        "player_id": entry["player_id"],
        "total_quarters": total_quarters,
        "games_played": games_played,
        # Precise ratio. Clients round the displayed average once.
        "average_per_game": total_quarters / games_played if games_played else 0.0,
        "seasons_played": len(seasons),
        "titles": sorted(title_seasons),
        "best_season": best_season,
        "current_season": current_label,
        "seasons": seasons,
        "streaks": _streaks([row[3] for row in mine]),
        "best_game": best_game,
        "worst_game": worst_game,
    }


def career(service: Any, name: str) -> dict[str, Any] | None:
    """Career data for a live data service."""
    labeled, bounds = labeled_rounds(service)
    return career_from_labeled(labeled, name, bounds.label, index=_name_index(service))
