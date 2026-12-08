"""Season lines and champions for a player profile.

Each prior-season workbook is one season. The checked-in archive tags every
historical row with that workbook. 2017-2018 and 2018-2019 overlap by range
(the 2017-2018 book includes 2018-12-31, and 2018-2019 starts 2018-06-23), so a
row that is in the archive keeps the workbook tag. Any other round uses the
workbook whose first date is the latest start on or before the round.

The current season is the live sheet window: the first dated primary_sheet
round, which is 2026-07-20 in production, through today. That row matches the
profile scoreboard. It shows a finish, and it does not award a title, because
the sheet is still being played.

The workbooks do not name a champion. The champion of a completed season is
whoever has the most quarters. A tie shares the finish, and each of those
players is a champion.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any

from .unified_data_service import is_scored_round

ARCHIVE_PATH = Path(__file__).resolve().parent.parent / "data" / "historical_rounds.json"

SEASON_STARTS: tuple[tuple[str, date], ...] = (
    ("2017-2018", date(2017, 6, 21)),
    ("2018-2019", date(2018, 6, 23)),
    ("2019-2020", date(2019, 7, 27)),
    ("2020-2021", date(2020, 8, 1)),
    ("2021-2022", date(2021, 7, 24)),
    ("2022-2023", date(2022, 7, 19)),
    ("2023-2024", date(2023, 7, 26)),
    ("2024-2025", date(2024, 7, 23)),
    ("2025-2026", date(2025, 7, 21)),
    ("2026-2027", date(2026, 7, 20)),
)
CURRENT_SEASON = "2026-2027"
CAREER = "Career"


@dataclass(frozen=True)
class SeasonBounds:
    """Which dates count as the current season on the profile scoreboard."""

    start: date | None
    end: date | None
    label: str
    # No live sheet yet: every non-archive round is the current season, matching
    # the scoreboard fallback.
    fallback_non_historical: bool = False


def bounds_for(*, canonical: bool, canonical_year: int | None, primary_sheet_start: date | None) -> SeasonBounds:
    """Current-season window. Canonical mode uses the configured calendar year."""
    if canonical:
        if canonical_year is None:
            return SeasonBounds(None, None, CURRENT_SEASON)
        return SeasonBounds(date(canonical_year, 1, 1), date(canonical_year + 1, 1, 1), str(canonical_year))
    if primary_sheet_start is None:
        return SeasonBounds(None, None, CURRENT_SEASON, fallback_non_historical=True)
    return SeasonBounds(primary_sheet_start, None, CURRENT_SEASON)


def _score_key(score: Any) -> int | float | None:
    if score is None:
        return None
    number = float(score)
    return int(number) if number.is_integer() else number


@cache
def _archive_index() -> dict[tuple[str, str, int | float], str]:
    if not ARCHIVE_PATH.is_file():
        return {}
    index: dict[tuple[str, str, int | float], str] = {}
    for row in json.loads(ARCHIVE_PATH.read_text()):
        key = (row["date"], str(row["member"]).strip().casefold(), _score_key(row["score"]))
        index.setdefault(key, row["season"])
    return index


def window_season(day: date) -> str:
    """Workbook whose first date is the latest start on or before ``day``."""
    chosen = SEASON_STARTS[0][0]
    for label, start in SEASON_STARTS:
        if day >= start:
            chosen = label
        else:
            break
    return chosen


def _played_on(round_data: Any) -> date | None:
    raw = getattr(round_data, "date_sortable", None)
    try:
        return date.fromisoformat(raw) if raw else None
    except (TypeError, ValueError):
        return None


def season_name(round_data: Any, bounds: SeasonBounds) -> str | None:
    """Season label for one round, using the pre-alias member string."""
    source = getattr(round_data, "source", None)
    if bounds.fallback_non_historical and source != "historical_sheet":
        return bounds.label
    day = _played_on(round_data)
    in_current = (
        day is not None
        and bounds.start is not None
        and day >= bounds.start
        and (bounds.end is None or day < bounds.end)
    )
    if in_current:
        return bounds.label
    if day is None:
        return None
    archived = _archive_index().get(
        (day.isoformat(), (getattr(round_data, "member", None) or "").strip().casefold(), _score_key(round_data.score))
    )
    if archived:
        return archived
    return window_season(day)


def _accumulate(labeled: list[tuple[str | None, Any]]) -> dict[str, dict[str, list[float]]]:
    """season -> member -> scored quarters. Names are the post-alias display names."""
    totals: dict[str, dict[str, list[float]]] = {}
    for season, round_data in labeled:
        if not season or not is_scored_round(round_data):
            continue
        member = (getattr(round_data, "member", None) or "").strip()
        if not member:
            continue
        totals.setdefault(season, {}).setdefault(member, []).append(float(round_data.score))
    return totals


def _finish(quarters: float, ordered: list[float]) -> tuple[int, bool]:
    """Shared finish: two players on the same total both get the better rank."""
    rank = 1 + sum(1 for other in ordered if other > quarters)
    return rank, ordered.count(quarters) > 1


def _line(season: str, scores: list[float], ordered: list[float] | None, current: bool) -> dict[str, Any]:
    total = sum(scores)
    finish, tied = (None, False) if ordered is None else _finish(total, ordered)
    return {
        "season": season,
        "rounds": len(scores),
        "quarters": total,
        "average": total / len(scores),
        "best": max(scores),
        "worst": min(scores),
        "finish": finish,
        "field_size": None if ordered is None else len(ordered),
        "current": current,
        "tied": tied,
    }


def _season_order(seasons: set[str], current_label: str) -> list[str]:
    known = [label for label, _start in SEASON_STARTS if label in seasons]
    extra = sorted(season for season in seasons if season not in set(known) and season != current_label)
    if current_label in seasons and current_label not in known:
        extra.append(current_label)
    return known + extra


def championships(labeled: list[tuple[str | None, Any]]) -> dict[str, list[str]]:
    """season -> display names that tied for the most quarters."""
    winners: dict[str, list[str]] = {}
    for season, players in _accumulate(labeled).items():
        best = max(sum(scores) for scores in players.values())
        winners[season] = sorted(member for member, scores in players.items() if sum(scores) == best)
    return winners


def _owns(round_data: Any, member_name: str, player_id: int | None, match_name: bool) -> bool:
    if player_id is not None and getattr(round_data, "player_id", None) == player_id:
        return True
    if not match_name:
        return False
    return (getattr(round_data, "member", None) or "").strip().casefold() == member_name.strip().casefold()


def build_player_card(
    labeled: list[tuple[str | None, Any]],
    member_name: str,
    player_id: int | None,
    current_label: str,
    *,
    match_name: bool = True,
) -> dict[str, Any]:
    """One row per season the player scored, a career row, and their titles."""
    totals = _accumulate(labeled)
    lines: list[dict[str, Any]] = []
    titles: list[str] = []
    career: list[float] = []
    for season in _season_order(set(totals), current_label):
        scores = _scores_for_player(labeled, season, member_name, player_id, match_name)
        if not scores:
            continue
        ordered = _field_totals(labeled, totals[season], season, member_name, player_id, match_name, scores)
        line = _line(season, scores, ordered, season == current_label)
        lines.append(line)
        career.extend(scores)
        # The live sheet is still being played. A finish of 1 there is the
        # current lead, not a completed title.
        if line["finish"] == 1 and season != current_label:
            titles.append(season)
    if career:
        lines.append(_line(CAREER, career, None, False))
    return {"season_lines": lines, "championships": titles}


def _field_totals(
    labeled: list[tuple[str | None, Any]],
    players: dict[str, list[float]],
    season: str,
    member_name: str,
    player_id: int | None,
    match_name: bool,
    scores: list[float],
) -> list[float]:
    """One total per display name, with this player's names collapsed into one."""
    owned: set[str] = set()
    for label, round_data in labeled:
        if label != season or not is_scored_round(round_data):
            continue
        if _owns(round_data, member_name, player_id, match_name):
            owned.add((getattr(round_data, "member", None) or "").strip())
    others = [sum(rows) for member, rows in players.items() if member not in owned]
    return others + [sum(scores)]


def labeled_rounds(service: Any) -> tuple[list[tuple[str | None, Any]], SeasonBounds]:
    """Alias-aware rounds paired with the season of the pre-alias name."""
    raw = service.get_all_rounds()
    bounds = _bounds_from_service(service)
    labels = [season_name(row, bounds) for row in raw]
    shown = service.display_rounds(raw)
    if len(shown) != len(labels):
        labels = [season_name(row, bounds) for row in shown]
    return list(zip(labels, shown)), bounds


def _bounds_from_service(service: Any) -> SeasonBounds:
    from ..schemas.round_identity import read_round_identity_config
    from .canonical_round_reads import canonical_mode

    db = service._get_db()
    if canonical_mode(db):
        year = read_round_identity_config(db).season
        return bounds_for(canonical=True, canonical_year=year, primary_sheet_start=None)
    start = min((day for day, row in service._dated_rounds() if row.source == "primary_sheet"), default=None)
    return bounds_for(canonical=False, canonical_year=None, primary_sheet_start=start)


def card_for_service(service: Any, member_name: str, player_id: int | None, match_name: bool) -> dict[str, Any]:
    labeled, bounds = labeled_rounds(service)
    return build_player_card(labeled, member_name or "", player_id, bounds.label, match_name=match_name)


def champions_for_service(service: Any) -> list[dict[str, Any]]:
    from .member_aliases import load_alias_index

    labeled, bounds = labeled_rounds(service)
    titles = championships(labeled)
    index = load_alias_index(service._get_db()) or {}
    by_name: dict[str, dict[str, Any]] = {}
    for season in _season_order(set(titles) - {bounds.label}, bounds.label):
        for name in titles[season]:
            row = by_name.setdefault(name, {"player_id": index.get(name.casefold()), "name": name, "seasons": []})
            row["seasons"].append(season)
    return [by_name[name] for name in sorted(by_name)]


def _scores_for_player(
    labeled: list[tuple[str | None, Any]],
    season: str,
    member_name: str,
    player_id: int | None,
    match_name: bool,
) -> list[float]:
    scores: list[float] = []
    for label, round_data in labeled:
        if label != season or not is_scored_round(round_data):
            continue
        if _owns(round_data, member_name, player_id, match_name):
            scores.append(float(round_data.score))
    return scores
