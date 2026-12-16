"""Head-to-head and rivalry records across the archive and the current season.

Same round pipeline as the all-time leaderboard: ``labeled_rounds`` pairs
every scored round with its season, alias-resolved, with workbook rows a
canonical read already counts dropped, so a game is never counted twice.
Archive nicknames roll up through ``ARCHIVE_NAME_ALIASES``; bare Bill, Paul,
Bob, Jeff, Scott, and X keep their own identity.

A game is every round that shares a ``game_key`` — (source, date, group,
location) for sheet rows, one key per saved app game. Two players are
head-to-head in a game when both have a scored row in it. The higher score
wins the game; equal scores are a tie. The net is A's score minus B's,
summed over shared games.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .season_card import _identity, _name_index, _season_order, labeled_rounds
from .unified_data_service import is_scored_round

# The old workbooks' running guest subtotal, never a player. The archive and
# the importer already drop it; this guard keeps it out of any future import.
_SUBTOTAL_NAMES = {"pigeons"}


@dataclass
class _Game:
    """One game: a season, a day, and each identity's money that game."""

    season: str
    day: str
    scores: dict[tuple, float] = field(default_factory=dict)


def _game_key(round_data: Any) -> tuple:
    key = getattr(round_data, "game_key", None)
    if key is not None:
        return ("key", key)
    return (
        getattr(round_data, "source", None),
        getattr(round_data, "date_sortable", None),
        getattr(round_data, "group", None),
        getattr(round_data, "location", None),
    )


def _display_name(names: dict[str, int]) -> str:
    return max(names, key=lambda name: (names[name], len(name)))


def _games_from_labeled(
    labeled: list[tuple[str | None, Any]], index: dict[str, int] | None
) -> tuple[dict[tuple, _Game], dict[tuple, dict[str, Any]]]:
    """Games keyed like the importer, and one display directory per identity.

    Aliases are verified so one identity never lands on two rows of a game.
    If a future alias breaks that, the rows merge into one score for the game
    rather than playing a head-to-head against itself.
    """
    games: dict[tuple, _Game] = {}
    directory: dict[tuple, dict[str, Any]] = {}
    for season, round_data in labeled:
        if not season or not is_scored_round(round_data):
            continue
        member = (getattr(round_data, "member", None) or "").strip()
        if not member or member.casefold() in _SUBTOTAL_NAMES:
            continue
        key = _identity(round_data, index)
        if key is None:
            continue
        day = getattr(round_data, "date_sortable", None) or ""
        game = games.setdefault(_game_key(round_data), _Game(season=season, day=day))
        game.scores[key] = game.scores.get(key, 0.0) + float(round_data.score)
        entry = directory.setdefault(
            key,
            {"names": {}, "player_id": key[1] if key[0] == "id" else None},
        )
        if key[0] == "id":
            entry["player_id"] = key[1]
        entry["names"][member] = entry["names"].get(member, 0) + 1
    return games, directory


def _resolve(name: str, directory: dict[tuple, dict[str, Any]], index: dict[str, int] | None) -> tuple | None:
    """The identity a leaderboard-style name points at, or None when unknown."""
    raw = name.strip()
    if not raw:
        return None
    if index:
        player_id = index.get(raw.casefold())
        if player_id is not None and ("id", player_id) in directory:
            return ("id", player_id)
    key = ("name", raw.casefold())
    return key if key in directory else None


def _player_json(key: tuple, directory: dict[tuple, dict[str, Any]]) -> dict[str, Any]:
    entry = directory[key]
    return {"member": _display_name(entry["names"]), "player_id": entry["player_id"]}


def _record() -> dict[str, Any]:
    return {"wins": 0, "losses": 0, "ties": 0, "games": 0, "net_quarters": 0.0}


def _score(shared_game: _Game, key_a: tuple, key_b: tuple, record: dict[str, Any]) -> None:
    a = shared_game.scores[key_a]
    b = shared_game.scores[key_b]
    record["games"] += 1
    record["net_quarters"] += a - b
    if a > b:
        record["wins"] += 1
    elif a < b:
        record["losses"] += 1
    else:
        record["ties"] += 1


def head_to_head_from_labeled(
    labeled: list[tuple[str | None, Any]],
    name_a: str,
    name_b: str,
    current_label: str,
    *,
    limit: int = 10,
    index: dict[str, int] | None = None,
) -> dict[str, Any] | None:
    """Record between two players, or None when either name has no scored games."""
    games, directory = _games_from_labeled(labeled, index)
    key_a = _resolve(name_a, directory, index)
    key_b = _resolve(name_b, directory, index)
    if key_a is None or key_b is None or key_a == key_b:
        return None

    overall = _record()
    seasons: dict[str, dict[str, Any]] = {}
    shared: list[dict[str, Any]] = []
    for game in games.values():
        if key_a not in game.scores or key_b not in game.scores:
            continue
        _score(game, key_a, key_b, overall)
        season = seasons.setdefault(game.season, {"season": game.season, **_record()})
        _score(game, key_a, key_b, season)
        a, b = game.scores[key_a], game.scores[key_b]
        shared.append(
            {
                "date": game.day or None,
                "season": game.season,
                "player_a_score": a,
                "player_b_score": b,
                "winner": "a" if a > b else "b" if b > a else "tie",
            }
        )
    shared.sort(key=lambda row: (row["date"] or "", row["season"]), reverse=True)

    return {
        "player_a": _player_json(key_a, directory),
        "player_b": _player_json(key_b, directory),
        "record": {field: overall[field] for field in ("wins", "losses", "ties")},
        "games_together": overall["games"],
        "net_quarters": overall["net_quarters"],
        "seasons": [
            {key: seasons[season][key] for key in ("season", "wins", "losses", "ties", "games", "net_quarters")}
            for season in _season_order(set(seasons), current_label)
        ],
        "recent_games": shared[: max(limit, 0)],
    }


def rivals_from_labeled(
    labeled: list[tuple[str | None, Any]],
    name: str,
    current_label: str,
    *,
    min_games: int = 5,
    limit: int = 10,
    index: dict[str, int] | None = None,
) -> dict[str, Any] | None:
    """Top rivals by games together, or None when the player has no scored games."""
    games, directory = _games_from_labeled(labeled, index)
    key = _resolve(name, directory, index)
    if key is None:
        return None

    records: dict[tuple, dict[str, Any]] = {}
    for game in games.values():
        if key not in game.scores:
            continue
        for opponent in game.scores:
            if opponent == key:
                continue
            record = records.setdefault(opponent, _record())
            _score(game, key, opponent, record)

    rivals = []
    for opponent, record in records.items():
        if record["games"] < min_games:
            continue
        rivals.append(
            {
                **_player_json(opponent, directory),
                "record": {field: record[field] for field in ("wins", "losses", "ties")},
                "games_together": record["games"],
                "net_quarters": record["net_quarters"],
            }
        )
    rivals.sort(key=lambda row: (-row["games_together"], row["member"].casefold()))

    return {
        "player": _player_json(key, directory),
        "min_games": min_games,
        "rivals": rivals[: max(limit, 0)],
    }


def head_to_head(service: Any, name_a: str, name_b: str, *, limit: int = 10) -> dict[str, Any] | None:
    """Record between two players for a live data service."""
    labeled, bounds = labeled_rounds(service)
    return head_to_head_from_labeled(labeled, name_a, name_b, bounds.label, limit=limit, index=_name_index(service))


def rivals(service: Any, name: str, *, min_games: int = 5, limit: int = 10) -> dict[str, Any] | None:
    """Top rivals for a live data service."""
    labeled, bounds = labeled_rounds(service)
    return rivals_from_labeled(
        labeled, name, bounds.label, min_games=min_games, limit=limit, index=_name_index(service)
    )
