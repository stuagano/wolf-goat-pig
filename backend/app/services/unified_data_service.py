"""Unified data service that merges data from all sources.

This service provides a single view of all game data by merging:
1. Primary spreadsheet (season-of-record Google Sheet)
2. Database (games recorded directly in the app)

The old transition-era writable sheet copy is no longer read — it held prior-
season rounds and was polluting the 2026-27 leaderboard after the sheet cutover.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from ..database import get_db
from ..models import GamePlayerResult, GameRecord, GameStateModel, LegacyRound
from ..utils.time import utc_now
from .completed_game_service import round_played_at
from .member_aliases import RETIRED_SHEET_SOURCE, SHEET_SOURCES
from .round_identity import course_name, group_rounds, link_saved_cards, normalized, round_day
from .spreadsheet_sync_service import PRIMARY_SHEET_ID, RoundResult, SpreadsheetSyncService

logger = logging.getLogger(__name__)

DUPLICATE_WINDOW_DAYS = 6


def is_scored_round(round_result: Any) -> bool:
    """A recorded, score-eligible total. Unknown and provisional results stay out."""
    return round_result.score is not None and getattr(round_result, "score_eligible", True) is not False


@dataclass
class UnifiedRound:
    """A round result from any source."""

    date: str  # DD-Mon format for display
    date_sortable: str | None  # Known played date only in canonical mode
    group: str
    member: str
    score: float | None  # Unknown is not zero; retain fractional quarters
    location: str | None
    duration: str | None = None
    source: str = "unknown"  # "primary_sheet", "writable_sheet", "database"
    # Per-hole detail — only ever populated for rounds scored live in the app
    # or recorded via scorecard scan (both write real GamePlayerResult rows).
    # Legacy/sheet-only rounds never have this; it's just a running total.
    hole_scores: list[dict[str, Any]] | None = None
    # Rows from one game share a key; used to match app/member copies to the sheet.
    game_key: tuple | None = None
    # The saved game's UUID, when this round is backed by a reachable app card.
    # Sheet-only and member-posted rounds have none; linking copies it onto
    # sheet rows only when exactly one app game matches them unambiguously.
    game_id: str | None = None
    # True only when ``date_sortable`` is the date the round was played rather
    # than the date the app finished or uploaded it. Dedup trusts a known date.
    played_date_known: bool = False
    player_id: int | None = None
    participant_id: str | None = None
    score_eligible: bool = True
    detail_coverage: str | None = None

    def __hash__(self):
        """Canonical identity is the persisted UUID/participant, never labels or totals."""
        if self.source == "canonical":
            return hash((self.source, self.game_key))
        return hash((self.date, self.group, self.member, self.score))

    def __eq__(self, other):
        if not isinstance(other, UnifiedRound):
            return False
        if self.source == "canonical" or other.source == "canonical":
            return self.source == other.source and self.game_key == other.game_key
        return (
            self.date == other.date
            and self.group == other.group
            and self.member == other.member
            and self.score == other.score
        )


@dataclass
class UnifiedLeaderboardEntry:
    """A player's aggregated stats across all sources."""

    member: str
    quarters: float = 0  # Total quarters won/lost
    rounds: int = 0  # Number of rounds played
    average: float | None = 0.0  # None when canonical scored sample is empty
    best_round: float | None = 0  # Best single round score
    worst_round: float | None = 0  # Worst single round score
    sources: set[str] = field(default_factory=set)  # Which sources contributed data
    player_id: int | None = None
    known_participation_count: int = 0
    incomplete_round_count: int = 0

    def recalculate_average(self):
        """Recalculate average based on total and rounds."""
        if self.rounds > 0:
            self.average = self.quarters / self.rounds


def _record_scored_round(entry: UnifiedLeaderboardEntry, score: float) -> None:
    entry.quarters += score
    entry.rounds += 1
    entry.best_round = score if entry.rounds == 1 else max(entry.best_round, score)
    entry.worst_round = score if entry.rounds == 1 else min(entry.worst_round, score)
    entry.recalculate_average()


def _keep_first(rounds: dict[tuple, UnifiedRound], r: UnifiedRound) -> None:
    """Remove exact cache duplicates without collapsing distinct source games."""
    rounds.setdefault((r.game_key, r.source, r.date_sortable, r.group, r.location, r.member, r.score), r)


class UnifiedDataService:
    """Service that merges data from spreadsheets and database."""

    def __init__(self, db: Session | None = None):
        self.primary_sheet = SpreadsheetSyncService(PRIMARY_SHEET_ID)
        self._db = db
        self._canonical: bool | None = None

    def use_canonical(self, value: bool) -> None:
        """Remember the mode resolved for this request so helpers do not read it again."""
        self._canonical = bool(value)

    def resolve_canonical(self) -> bool:
        """Reader mode for this service. One lookup, then the stored answer."""
        if self._canonical is None:
            from .canonical_round_reads import canonical_mode

            self._canonical = canonical_mode(self._get_db())
        return self._canonical

    def _get_db(self) -> Session:
        """Get database session."""
        if self._db:
            return self._db
        return next(get_db())

    def _parse_sheet_date(self, date_str: str) -> str:
        """Convert a sheet date to YYYY-MM-DD for sorting.

        A year already on the cell is kept. A bare DD-Mon still assumes the
        current year, and a date more than 30 days ahead moves back one year.
        """
        text = (date_str or "").strip()
        if not text:
            return date_str
        for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%B-%Y"):
            try:
                return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        try:
            current_year = utc_now().year
            dt = datetime.strptime(f"{text}-{current_year}", "%d-%b-%Y")
            if dt > utc_now() and (dt - utc_now()).days > 30:
                dt = dt.replace(year=current_year - 1)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            return date_str

    def _sheet_round_to_unified(self, r: RoundResult, source: str) -> UnifiedRound:
        """Convert a spreadsheet round to unified format."""
        return UnifiedRound(
            date=r.date,
            date_sortable=self._parse_sheet_date(r.date),
            group=r.group,
            member=r.member,
            score=r.score,
            location=r.location,
            duration=r.duration,
            source=source,
            game_key=(source, r.date, r.group, r.location),
        )

    def _legacy_round_to_unified(self, r: LegacyRound) -> UnifiedRound:
        """Convert a legacy_rounds DB row to unified format."""
        try:
            dt = datetime.strptime(r.date, "%Y-%m-%d")
            date_display = dt.strftime("%-d-%b")
        except ValueError:
            date_display = r.date
        return UnifiedRound(
            date=date_display,
            date_sortable=r.date,
            # Member posts may omit group/location; the API models require strings.
            group=r.group or "",
            member=r.member,
            score=r.score,
            location=r.location or "",
            duration=r.duration,
            source=r.source,
            hole_scores=r.hole_scores if isinstance(r.hole_scores, list) and r.hole_scores else None,
            game_key=(
                ("member", r.date, r.submitted_by_profile_id)
                if r.source == "member"
                else (r.source, r.date, r.group, r.location)
            ),
        )

    def _db_result_to_unified(
        self, result: GamePlayerResult, record: GameRecord, game: GameStateModel | None = None
    ) -> UnifiedRound:
        """Convert a database game result to unified format."""
        # Convert database date format to DD-Mon
        try:
            dt = datetime.fromisoformat(round_played_at(record, game).replace("Z", "+00:00"))
            date_display = dt.strftime("%-d-%b")
            date_sortable = dt.strftime("%Y-%m-%d")
        except (ValueError, AttributeError):
            date_display = "Unknown"
            date_sortable = "1900-01-01"

        settings = record.game_settings
        explicit_date = isinstance(settings, dict) and bool(settings.get("played_at"))
        scan_date = game is not None and isinstance(game.state, dict) and game.state.get("source") == "scorecard_scan"
        played_date_known = date_display != "Unknown" and bool(explicit_date or scan_date)

        return UnifiedRound(
            date=date_display,
            date_sortable=date_sortable,
            group="A",  # Database doesn't track groups
            member=result.player_name,
            score=int(result.total_earnings),  # Convert earnings to quarters
            location=record.course_name or "Unknown",
            duration=(f"{record.game_duration_minutes}:00" if record.game_duration_minutes else None),
            source="database",
            hole_scores=result.hole_scores if isinstance(result.hole_scores, list) and result.hole_scores else None,
            game_key=("database", record.id),
            # Only a reachable saved game can be opened as a card; a GameRecord
            # whose game_state row is gone must not advertise a dead route.
            game_id=str(game.game_id) if game is not None and game.game_id else None,
            played_date_known=played_date_known,
            player_id=getattr(result, "player_profile_id", None),
        )

    def get_all_rounds(
        self,
        include_database: bool = True,
        use_sheet_cache: bool = True,
    ) -> list[UnifiedRound]:
        """Get all rounds from all sources, deduplicated.

        Args:
            include_database: Whether to include in-app GameRecord results.
            use_sheet_cache: When True (default), read sheet data from the
                legacy_rounds DB cache (synced every 2h) instead of calling
                the Sheets API live. Pass False only when populating that cache.

        Returns:
            List of unified rounds, sorted by date (most recent first).
        """
        from .canonical_round_reads import accepted_rows

        db = self._get_db()
        if self.resolve_canonical():
            rows, eligible = accepted_rows(db)
            return sorted(
                [
                    UnifiedRound(
                        date=record.played_on.strftime("%-d-%b") if record.played_on else record.raw_date or "Unknown",
                        date_sortable=record.played_on.isoformat() if record.played_on else None,
                        group=record.group or "",
                        member=result.player_name,
                        score=result.total_earnings,
                        location=record.course_name,
                        source="canonical",
                        game_id=str(record.game_id),
                        game_key=(str(record.game_id), result.participant_id),
                        participant_id=result.participant_id,
                        player_id=getattr(result, "player_profile_id", None),
                        played_date_known=record.played_on is not None,
                        score_eligible=record.id in eligible and record.played_on is not None,
                        detail_coverage=record.detail_coverage,
                        hole_scores=result.hole_scores,
                    )
                    for record, result in rows
                ],
                key=lambda r: (r.date_sortable or "", r.game_id, r.participant_id),
                reverse=True,
            )

        return self.get_legacy_rounds(include_database=include_database, use_sheet_cache=use_sheet_cache)

    def get_legacy_rounds(self, *, include_database=True, use_sheet_cache=True):
        """Explicit pre-cutover authority, independent of writer/reader mode."""
        all_rounds: dict[tuple, UnifiedRound] = {}

        if use_sheet_cache:
            # Fast path: read from legacy_rounds DB cache
            try:
                db = self._get_db()
                # Exclude pending member-posted rounds — they are not
                # authoritative until a foursome member attests them. Sheet/db
                # rows default to status='attested' so they are unaffected.
                # Also skip retired writable_sheet rows from the prior season.
                for r in (
                    db.query(LegacyRound)
                    .filter(LegacyRound.status != "pending", LegacyRound.source != RETIRED_SHEET_SOURCE)
                    .all()
                ):
                    unified = self._legacy_round_to_unified(r)
                    _keep_first(all_rounds, unified)
            except Exception as e:
                logger.warning(f"Failed to read legacy_rounds cache: {e}")
        else:
            # Slow path: live Sheets API — used only by the sync job itself.
            # Primary season sheet only; the old writable copy is retired.
            try:
                for r in self.primary_sheet.get_all_rounds():
                    unified = self._sheet_round_to_unified(r, "primary_sheet")
                    _keep_first(all_rounds, unified)
            except Exception as e:
                logger.warning(f"Failed to fetch primary sheet: {e}")

        # Merge in-app GameRecord results
        if include_database:
            try:
                db = self._get_db()
                records = (
                    db.query(GameRecord, GameStateModel)
                    .outerjoin(GameStateModel, GameStateModel.game_id == GameRecord.game_id)
                    .filter(GameRecord.completed_at.isnot(None))
                    .all()
                )
                for record, game in records:
                    results = db.query(GamePlayerResult).filter(GamePlayerResult.game_record_id == record.id).all()
                    for result in results:
                        unified = self._db_result_to_unified(result, record, game)
                        # Distinct participants can share both a name and a score.
                        # Sheet copies are reconciled by whole game below.
                        all_rounds[("database", result.id)] = unified
            except Exception as e:
                logger.warning(f"Failed to fetch database records: {e}")

        rounds = self._drop_sheet_duplicates(list(all_rounds.values()))
        return sorted(rounds, key=lambda r: r.date_sortable, reverse=True)

    @staticmethod
    def _drop_sheet_duplicates(rounds: list[UnifiedRound]) -> list[UnifiedRound]:
        """The sheet is authoritative: drop app/member games the sheet already has.

        App rounds are dated when finished or scanned, and scans or posts can be
        off by a few quarters or a spelling, so a game matches a sheet game within
        DUPLICATE_WINDOW_DAYS that has the same players or the same totals. A round
        whose real played date is known only matches that same day, so a foursome
        replaying later in the week keeps its own round.

        Suppressing a duplicate total is a weaker claim than identifying a card, so
        the saved game id and its per-hole detail come from ``link_saved_cards``
        instead of this approximate match.
        """
        sheet_games = group_rounds([r for r in rounds if r.source in SHEET_SOURCES])
        other_games = group_rounds([r for r in rounds if r.source not in SHEET_SOURCES])
        link_saved_cards(sheet_games, other_games)

        indexed = [
            (round_day(g), {normalized(r.member) for r in g}, sorted(r.score for r in g), g) for g in sheet_games
        ]
        kept = [r for g in sheet_games for r in g]
        for g in other_games:
            day, players, totals = round_day(g), {normalized(r.member) for r in g}, sorted(r.score for r in g)
            window = 0 if g[0].played_date_known else DUPLICATE_WINDOW_DAYS
            course = course_name(g[0].location)
            matches = [
                sheet
                for sheet_day, sheet_players, sheet_totals, sheet in indexed
                if day
                and sheet_day
                and abs((sheet_day - day).days) <= window
                and (sheet_players == players or sheet_totals == totals)
                # A known course never matches a different known course.
                and not (course and course_name(sheet[0].location) and course_name(sheet[0].location) != course)
            ]
            if not matches:
                kept.extend(g)
        return kept

    def get_unified_leaderboard(self) -> list[UnifiedLeaderboardEntry]:
        """Rank players by the current season, the same total as the profile card.

        Recorded app names such as the 2026-04-09 first names roll into the
        roster profile when that round is in the season. Sheet text is left
        as synced. Pass scope=all on the rounds and scores endpoints for every
        scored round.
        """
        if self.resolve_canonical():
            entries = {}
            for row in self._stats_rounds():
                if row.player_id is None:
                    continue
                entry = entries.setdefault(
                    row.player_id,
                    UnifiedLeaderboardEntry(
                        member=row.member, player_id=row.player_id, average=None, best_round=None, worst_round=None
                    ),
                )
                entry.known_participation_count += 1
                entry.sources.add(row.source)
                if not is_scored_round(row):
                    entry.incomplete_round_count += 1
                    continue
                _record_scored_round(entry, row.score)
            return sorted(entries.values(), key=lambda e: (-e.quarters, e.player_id))

        player_stats: dict[str, UnifiedLeaderboardEntry] = {}
        for round_data in self._stats_rounds():
            if not is_scored_round(round_data):
                continue
            entry = player_stats.setdefault(round_data.member, UnifiedLeaderboardEntry(member=round_data.member))
            entry.sources.add(round_data.source)
            _record_scored_round(entry, round_data.score)
        return sorted(player_stats.values(), key=lambda e: e.quarters, reverse=True)

    def _dated_rounds(self) -> list[tuple[date, UnifiedRound]]:
        """Rounds with a parseable ISO date, in the order get_all_rounds returns them."""
        dated: list[tuple[date, UnifiedRound]] = []
        for round_data in self.get_all_rounds():
            try:
                dated.append((date.fromisoformat(round_data.date_sortable), round_data))
            except (TypeError, ValueError):
                logger.warning("Skipping round with invalid date: %r", round_data.date_sortable)
        return dated

    def _played_day(self, row: UnifiedRound, *, warn: bool = True) -> date | None:
        try:
            return date.fromisoformat(row.date_sortable)
        except (TypeError, ValueError):
            if warn:
                logger.warning("Skipping round with invalid date: %r", row.date_sortable)
            return None

    def _season_slice(
        self, rounds: list[UnifiedRound], *, canonical: bool, already_aliased: bool
    ) -> list[UnifiedRound]:
        """Current-season rows from a list already loaded for this request."""
        from ..schemas.round_identity import read_round_identity_config
        from .season_card import season_for_date

        if canonical:
            # A writer pause is not a reader cutover. Canonical readers, including
            # a recovery pause, use the same July-to-June season as every other caller.
            config = read_round_identity_config(self._get_db())
            label = f"{config.season}-{config.season + 1}" if config.season is not None else None
            picked = []
            for row in rounds:
                played = self._played_day(row, warn=False)
                if played is None or label is None:
                    continue
                if season_for_date(played) == label:
                    picked.append(row)
        else:
            dated = []
            for row in rounds:
                played = self._played_day(row)
                if played is not None:
                    dated.append((played, row))
            start = min((day for day, row in dated if row.source == "primary_sheet"), default=None)
            if start is None:
                picked = []
            else:
                label = season_for_date(start)
                # The open sheet starts on its first dated round, then runs to the next
                # season. A July 19 row is the previous season when the sheet opens on
                # July 20, including a later year whose season is derived from July 1.
                picked = [row for day, row in dated if day >= start and season_for_date(day) == label]
                picked = sorted(picked, key=lambda row: row.date_sortable or "", reverse=True)
        if already_aliased:
            return picked
        return self.display_rounds(picked)

    def get_season_rounds(self) -> list[UnifiedRound]:
        """Current-season rounds, newest first. Empty when the season start is unknown."""
        return self._season_slice(self.get_all_rounds(), canonical=self.resolve_canonical(), already_aliased=False)

    def _stats_rounds(
        self,
        rounds: list[UnifiedRound] | None = None,
        *,
        canonical: bool | None = None,
        already_aliased: bool = False,
    ) -> list[UnifiedRound]:
        """Current season, or every round when the legacy sheet has no start date."""
        if rounds is None:
            season = self.get_season_rounds()
            if season or any(row.source == "primary_sheet" for _, row in self._dated_rounds()):
                return season
            if self.resolve_canonical():
                return season
            # The archive is not a stand-in for the live sheet. All scored rounds
            # still reads it through get_all_rounds.
            return self.display_rounds([row for row in self.get_all_rounds() if row.source != "historical_sheet"])
        if canonical is None:
            canonical = self.resolve_canonical()
        season = self._season_slice(rounds, canonical=canonical, already_aliased=already_aliased)
        dated_sheet = any(
            row.source == "primary_sheet" and self._played_day(row, warn=False) is not None for row in rounds
        )
        if season or dated_sheet:
            return season
        if canonical:
            return season
        rest = [row for row in rounds if row.source != "historical_sheet"]
        return rest if already_aliased else self.display_rounds(rest)

    def display_rounds(self, rounds: list[UnifiedRound]) -> list[UnifiedRound]:
        """Roster names for stats reads. Sheet sync uses ``get_all_rounds`` instead."""
        from .member_aliases import apply_recorded_aliases

        try:
            return apply_recorded_aliases(rounds, self._get_db())
        except Exception:
            logger.warning("Skipping recorded-name aliases", exc_info=True)
            return list(rounds)

    def get_profile_history(self, player_id: int) -> list[UnifiedRound]:
        """Current-season rounds for one profile. Never match on display name."""
        return [r for r in self._stats_rounds() if r.player_id == player_id]

    def _rows_for_player(self, rounds: list[UnifiedRound], member_name: str, *, canonical: bool) -> list[UnifiedRound]:
        """Rows in ``rounds`` that belong to this recorded name."""
        from ..models import PlayerProfile
        from .member_aliases import load_alias_index, resolve_recorded_name

        index = load_alias_index(self._get_db()) or {}
        canonical_name, profile_id = resolve_recorded_name(member_name, index)
        if canonical:
            if profile_id is not None:
                return [row for row in rounds if row.player_id == profile_id]
            profiles = [
                profile
                for profile in self._get_db().query(PlayerProfile).all()
                if member_name.lower() in {(profile.name or "").lower(), (profile.legacy_name or "").lower()}
            ]
            return [row for row in rounds if row.player_id == profiles[0].id] if len(profiles) == 1 else []
        wanted = canonical_name.casefold()
        return [
            row
            for row in rounds
            if (row.member or "").casefold() == wanted or (profile_id is not None and row.player_id == profile_id)
        ]

    def get_player_history(self, member_name: str) -> list[UnifiedRound]:
        """Current-season rounds for a player.

        A recorded alias such as ``Stuart`` resolves to that roster profile.

        Args:
            member_name: Player name (case-insensitive match)

        Returns:
            List of rounds for the player, sorted by date (most recent first)
        """
        return self._rows_for_player(self._stats_rounds(), member_name, canonical=self.resolve_canonical())

    def history_from(
        self,
        rounds: list[UnifiedRound],
        member_name: str,
        player_id: int | None,
        *,
        canonical: bool,
        match_name: bool,
    ) -> list[UnifiedRound]:
        """Current-season history from rounds already loaded and aliased for this request."""
        season = self._stats_rounds(rounds, canonical=canonical, already_aliased=True)
        if not match_name:
            return [row for row in season if row.player_id == player_id]
        return self._rows_for_player(season, member_name, canonical=False)

    def player_season_card(
        self,
        member_name: str,
        player_id: int | None,
        *,
        match_name: bool = True,
        raw: list[UnifiedRound] | None = None,
        shown: list[UnifiedRound] | None = None,
        canonical: bool | None = None,
    ) -> dict[str, Any]:
        """Season-by-season lines for one profile. The scoreboard stays the current season."""
        from .season_card import card_for_service

        return card_for_service(
            self,
            member_name,
            player_id,
            match_name,
            raw=raw,
            shown=shown,
            canonical=canonical,
        )

    def season_champions(self) -> list[dict[str, Any]]:
        """Players who led a season in quarters, oldest title first."""
        from .season_card import champions_for_service

        return champions_for_service(self)

    def get_rounds_by_date(self, date: str) -> list[UnifiedRound]:
        """Get all rounds for a specific date.

        Args:
            date: Date in DD-Mon format (e.g., "27-Jan")

        Returns:
            List of rounds for that date
        """
        all_rounds = self.get_all_rounds()
        date_rounds = [r for r in all_rounds if r.date == date or r.date_sortable == date]
        return date_rounds

    def get_data_sources_status(self) -> dict[str, Any]:
        """Get status of all data sources.

        Returns:
            Status info for each source including record counts
        """
        if self.resolve_canonical():
            rows = self.get_all_rounds()
            empty = {"available": False, "record_count": 0}
            return {
                "primary_sheet": empty.copy(),
                "writable_sheet": empty.copy(),
                "database": {"available": True, "record_count": len(rows)},
                "unified_total": len(rows),
                "deduplicated_total": len(rows),
            }
        status: dict[str, Any] = {
            "primary_sheet": {
                "available": False,
                "record_count": 0,
                "id": PRIMARY_SHEET_ID,
            },
            "writable_sheet": {
                "available": False,
                "record_count": 0,
                "id": PRIMARY_SHEET_ID,
                "note": "Same workbook as primary_sheet (season of record)",
            },
            "database": {"available": False, "record_count": 0},
            "unified_total": 0,
            "deduplicated_total": 0,
        }

        try:
            db = self._get_db()
            primary_count = db.query(LegacyRound).filter(LegacyRound.source == "primary_sheet").count()
            status["primary_sheet"]["available"] = primary_count > 0
            status["primary_sheet"]["record_count"] = primary_count
        except Exception as e:
            status["primary_sheet"]["error"] = str(e)

        try:
            db = self._get_db()
            db_count = (
                db.query(GamePlayerResult)
                .join(GameRecord, GamePlayerResult.game_record_id == GameRecord.id)
                .filter(GameRecord.completed_at.isnot(None))
                .count()
            )
            status["database"]["available"] = True
            status["database"]["record_count"] = db_count
        except Exception as e:
            status["database"]["error"] = str(e)

        status["unified_total"] = status["primary_sheet"]["record_count"] + status["database"]["record_count"]

        try:
            db = self._get_db()
            status["deduplicated_total"] = (
                db.query(LegacyRound).filter(LegacyRound.source != RETIRED_SHEET_SOURCE).count()
            )
        except Exception:
            pass

        return status


# Singleton instance
_unified_service: UnifiedDataService | None = None


def shown_rounds(service: Any) -> list:
    """Roster names for a read. A double that only stubs ``get_all_rounds`` stays as recorded."""
    rows = service.get_all_rounds()
    if not isinstance(rows, list):
        return rows
    shown = service.display_rounds(rows)
    return shown if isinstance(shown, list) else rows


def get_unified_data_service(db: Session | None = None) -> UnifiedDataService:
    """Get the unified data service.

    Args:
        db: Optional database session. If not provided, uses global singleton.

    Returns:
        UnifiedDataService instance
    """
    global _unified_service
    if db:
        # If db provided, return a new instance with that session
        return UnifiedDataService(db=db)
    if _unified_service is None:
        _unified_service = UnifiedDataService()
    return _unified_service
