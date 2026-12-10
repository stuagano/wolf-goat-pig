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
# Last known workbook. Callers that mean "today" use current_season_label().
CURRENT_SEASON = SEASON_STARTS[-1][0]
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


def season_for_date(day: date) -> str:
    """July-to-June season for one calendar day.

    Known workbook starts stay in ``SEASON_STARTS``. After the last of those,
    the open season runs until the next July 1, and each later season starts
    on July 1. One function serves the card, the standings, and canonical reads.
    """
    chosen = SEASON_STARTS[0][0]
    for label, start in SEASON_STARTS:
        if day >= start:
            chosen = label
        else:
            break
    last_label, last_start = SEASON_STARTS[-1]
    if chosen != last_label or day < _july_first_after(last_start):
        return chosen
    start_year = day.year if (day.month, day.day) >= (7, 1) else day.year - 1
    return f"{start_year}-{start_year + 1}"


def _july_first_after(start: date) -> date:
    year = start.year + 1 if (start.month, start.day) >= (7, 1) else start.year
    return date(year, 7, 1)


def current_season_label(on: date | None = None) -> str:
    return season_for_date(on or date.today())


def next_season_start(label: str) -> date:
    """First day that is no longer ``label``. Known workbooks keep their start."""
    labels = [name for name, _start in SEASON_STARTS]
    if label in labels:
        index = labels.index(label)
        if index + 1 < len(labels):
            return SEASON_STARTS[index + 1][1]
    return date(int(label.split("-")[1]), 7, 1)


def _start_for_label(label: str) -> date:
    for name, start in SEASON_STARTS:
        if name == label:
            return start
    return date(int(label.split("-")[0]), 7, 1)


def bounds_for(*, canonical: bool, canonical_year: int | None, primary_sheet_start: date | None) -> SeasonBounds:
    """Current-season window from ``season_for_date``."""
    if canonical:
        if canonical_year is None:
            label = current_season_label()
            return SeasonBounds(None, None, label)
        label = f"{canonical_year}-{canonical_year + 1}"
        return SeasonBounds(_start_for_label(label), next_season_start(label), label)
    if primary_sheet_start is None:
        return SeasonBounds(None, None, current_season_label(), fallback_non_historical=True)
    label = season_for_date(primary_sheet_start)
    return SeasonBounds(primary_sheet_start, next_season_start(label), label)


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
    """Season for a round the archive did not tag. Same rule as every other caller."""
    return season_for_date(day)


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


@dataclass
class _Tally:
    """One person's scored rounds in a season. Linked ids share a tally."""

    scores: list[float]
    names: dict[str, int]
    player_id: int | None

    def display_name(self) -> str:
        return max(self.names, key=lambda name: (self.names[name], len(name)))


def _identity(round_data: Any, index: dict[str, int] | None) -> tuple[str, int | str] | None:
    """Linked rows share a player id. An unlinked guest stays their own name."""
    member = (getattr(round_data, "member", None) or "").strip()
    player_id = getattr(round_data, "player_id", None)
    if player_id is None and index is not None and member:
        player_id = index.get(member.casefold())
    if player_id is not None:
        return ("id", player_id)
    if not member:
        return None
    return ("name", member.casefold())


def _accumulate(
    labeled: list[tuple[str | None, Any]], index: dict[str, int] | None = None
) -> dict[str, dict[tuple, _Tally]]:
    """Season to one tally per linked player or unlinked guest."""
    totals: dict[str, dict[tuple, _Tally]] = {}
    for season, round_data in labeled:
        if not season or not is_scored_round(round_data):
            continue
        key = _identity(round_data, index)
        member = (getattr(round_data, "member", None) or "").strip()
        if key is None or not member:
            continue
        bucket = totals.setdefault(season, {})
        tally = bucket.get(key)
        if tally is None:
            player_id = key[1] if key[0] == "id" else None
            tally = _Tally(scores=[], names={}, player_id=player_id)
            bucket[key] = tally
        tally.scores.append(float(round_data.score))
        tally.names[member] = tally.names.get(member, 0) + 1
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


def _leaders(labeled: list[tuple[str | None, Any]], index: dict[str, int] | None = None) -> dict[str, list[_Tally]]:
    """Season to the tallies tied for the most quarters."""
    winners: dict[str, list[_Tally]] = {}
    for season, players in _accumulate(labeled, index).items():
        best = max(sum(tally.scores) for tally in players.values())
        winners[season] = [tally for tally in players.values() if sum(tally.scores) == best]
    return winners


def championships(labeled: list[tuple[str | None, Any]], index: dict[str, int] | None = None) -> dict[str, list[str]]:
    """Season to display names that tied for the most quarters."""
    return {
        season: sorted(tally.display_name() for tally in tallies)
        for season, tallies in _leaders(labeled, index).items()
    }


def build_player_card(
    labeled: list[tuple[str | None, Any]],
    member_name: str,
    player_id: int | None,
    current_label: str,
    *,
    match_name: bool = True,
    index: dict[str, int] | None = None,
) -> dict[str, Any]:
    """One row per season the player scored, a career row, and their titles."""
    totals = _accumulate(labeled, index)
    lines: list[dict[str, Any]] = []
    titles: list[str] = []
    career: list[float] = []
    for season in _season_order(set(totals), current_label):
        scores = _scores_for_player(labeled, season, member_name, player_id, match_name, index)
        if not scores:
            continue
        ordered = _field_totals(labeled, totals[season], season, member_name, player_id, match_name, scores, index)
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
    players: dict[tuple, _Tally],
    season: str,
    member_name: str,
    player_id: int | None,
    match_name: bool,
    scores: list[float],
    index: dict[str, int] | None,
) -> list[float]:
    """One total per identity. This player's identities count once."""
    owned: set[tuple] = set()
    for label, round_data in labeled:
        if label != season or not is_scored_round(round_data):
            continue
        if _owns(round_data, member_name, player_id, match_name, index):
            key = _identity(round_data, index)
            if key is not None:
                owned.add(key)
    others = [sum(tally.scores) for key, tally in players.items() if key not in owned]
    return others + [sum(scores)]


def workbook_rounds_missing_from(canonical: list[Any], legacy: list[Any]) -> list[Any]:
    """Workbook rows the canonical read does not already represent.

    A historical row yields to a canonical row with the same day, score, and
    player. Legacy sheet rows are not added: they do not outrank canonical results.
    """
    from .member_aliases import ARCHIVE_NAME_ALIASES, RECORDED_NAME_ALIASES, SHEET_SOURCES

    def recorded(row: Any) -> str:
        member = (getattr(row, "member", None) or "").strip()
        source = getattr(row, "source", None)
        if source == "historical_sheet":
            return ARCHIVE_NAME_ALIASES.get(member.casefold(), member)
        if source not in SHEET_SOURCES:
            return RECORDED_NAME_ALIASES.get(member.casefold(), member)
        return member

    def keys_for(row: Any) -> set[tuple]:
        day = getattr(row, "date_sortable", None) or ""
        score = _score_key(getattr(row, "score", None))
        found = {("name", day, recorded(row).casefold(), score)}
        player_id = getattr(row, "player_id", None)
        if player_id is not None:
            found.add(("id", day, player_id, score))
        return found

    occupied: set[tuple] = set()
    for row in canonical:
        occupied.update(keys_for(row))
    extra: list[Any] = []
    for row in legacy:
        if getattr(row, "source", None) != "historical_sheet":
            continue
        row_keys = keys_for(row)
        if occupied & row_keys:
            continue
        extra.append(row)
        occupied.update(row_keys)
    return extra


def career_source_rounds(service: Any, *, canonical: bool | None = None) -> list[Any]:
    """Canonical reads omit workbook rows. Add the ones they do not already count."""
    fetched = service.get_all_rounds()
    if not isinstance(fetched, list):
        return fetched
    raw = list(fetched)
    if canonical is None:
        from .canonical_round_reads import canonical_mode

        canonical = canonical_mode(service._get_db())
    if not canonical:
        return raw
    legacy = service.get_legacy_rounds(include_database=False)
    if not isinstance(legacy, list):
        return raw
    return raw + workbook_rounds_missing_from(raw, legacy)


def labeled_rounds(
    service: Any,
    *,
    raw: list[Any] | None = None,
    shown: list[Any] | None = None,
    canonical: bool | None = None,
) -> tuple[list[tuple[str | None, Any]], SeasonBounds]:
    """Alias-aware rounds paired with the season of the pre-alias name."""
    if raw is None:
        raw = career_source_rounds(service, canonical=canonical)
    if not isinstance(raw, list):
        raw = []
    bounds = _bounds_from_rounds(service, raw, canonical=canonical)
    labels = [season_name(row, bounds) for row in raw]
    if shown is None:
        shown = service.display_rounds(raw)
    if not isinstance(shown, list) or len(shown) != len(labels):
        rows = shown if isinstance(shown, list) else raw
        labels = [season_name(row, bounds) for row in rows]
        if not isinstance(shown, list):
            shown = raw
    return list(zip(labels, shown)), bounds


def _bounds_from_rounds(service: Any, rounds: list[Any], *, canonical: bool | None) -> SeasonBounds:
    from ..schemas.round_identity import read_round_identity_config
    from .canonical_round_reads import canonical_mode

    db = service._get_db()
    if canonical is None:
        canonical = canonical_mode(db)
    if canonical:
        year = read_round_identity_config(db).season
        return bounds_for(canonical=True, canonical_year=year, primary_sheet_start=None)
    start = None
    for row in rounds:
        if getattr(row, "source", None) != "primary_sheet":
            continue
        try:
            day = date.fromisoformat(getattr(row, "date_sortable", None))
        except (TypeError, ValueError):
            continue
        if start is None or day < start:
            start = day
    return bounds_for(canonical=False, canonical_year=None, primary_sheet_start=start)


def _name_index(service: Any) -> dict[str, int]:
    from .member_aliases import load_alias_index

    return load_alias_index(service._get_db()) or {}


def card_for_service(
    service: Any,
    member_name: str,
    player_id: int | None,
    match_name: bool,
    *,
    raw: list[Any] | None = None,
    shown: list[Any] | None = None,
    canonical: bool | None = None,
) -> dict[str, Any]:
    labeled, bounds = labeled_rounds(service, raw=raw, shown=shown, canonical=canonical)
    return build_player_card(
        labeled,
        member_name or "",
        player_id,
        bounds.label,
        match_name=match_name,
        index=_name_index(service),
    )


def latest_played_on(
    service: Any,
    member_name: str,
    player_id: int | None,
    *,
    match_name: bool,
    rounds: list[Any] | None = None,
) -> str | None:
    """Latest real game date across the archive, the sheet, and app rounds.

    ``1900-01-01`` is the placeholder for a row whose date did not parse.
    A service that cannot list rounds (a test double) returns None so the
    caller does not invent a date from the account column. ``rounds`` is the
    aliased career list when the caller already loaded it.
    """
    index = _name_index(service)
    if rounds is None:
        getter = getattr(service, "get_all_rounds", None)
        if not callable(getter):
            return None
        sample = getter()
        if not isinstance(sample, list):
            return None
        labeled, _bounds = labeled_rounds(service)
        rows = [row for _season, row in labeled]
    else:
        rows = rounds
    days = []
    for row in rows:
        if not _owns(row, member_name or "", player_id, match_name, index):
            continue
        day = _played_on(row)
        if day is None or day.year <= 1900:
            continue
        days.append(day)
    return max(days).isoformat() if days else None


def champions_for_service(service: Any) -> list[dict[str, Any]]:
    labeled, bounds = labeled_rounds(service)
    index = _name_index(service)
    titles = _leaders(labeled, index)
    by_key: dict[tuple, dict[str, Any]] = {}
    for season in _season_order(set(titles) - {bounds.label}, bounds.label):
        for tally in titles[season]:
            name = tally.display_name()
            key = ("id", tally.player_id) if tally.player_id is not None else ("name", name.casefold())
            row = by_key.setdefault(key, {"player_id": tally.player_id, "name": name, "seasons": []})
            if tally.player_id is not None:
                row["player_id"] = tally.player_id
            row["seasons"].append(season)
    return [by_key[key] for key in sorted(by_key, key=lambda item: by_key[item]["name"])]


def _owns(
    round_data: Any,
    member_name: str,
    player_id: int | None,
    match_name: bool,
    index: dict[str, int] | None = None,
) -> bool:
    if player_id is not None and getattr(round_data, "player_id", None) == player_id:
        return True
    if not match_name:
        return False
    member = (getattr(round_data, "member", None) or "").strip()
    if member.casefold() == member_name.strip().casefold():
        return True
    return player_id is not None and index is not None and index.get(member.casefold()) == player_id


def _scores_for_player(
    labeled: list[tuple[str | None, Any]],
    season: str,
    member_name: str,
    player_id: int | None,
    match_name: bool,
    index: dict[str, int] | None = None,
) -> list[float]:
    scores: list[float] = []
    for label, round_data in labeled:
        if label != season or not is_scored_round(round_data):
            continue
        if _owns(round_data, member_name, player_id, match_name, index):
            scores.append(float(round_data.score))
    return scores
