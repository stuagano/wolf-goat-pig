"""Unit tests for UnifiedDataService — date parsing, dedup, leaderboard aggregation."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from app.services.unified_data_service import (
    UnifiedDataService,
    UnifiedLeaderboardEntry,
    UnifiedRound,
)


def make_service():
    """Create a UnifiedDataService with mocked sheet clients."""
    with patch("app.services.unified_data_service.SpreadsheetSyncService"):
        db = MagicMock()
        db.get.return_value = None  # Explicit pre-cutover configuration.
        svc = UnifiedDataService(db=db)
    return svc


# ── UnifiedRound dataclass ────────────────────────────────────────────────────


class TestUnifiedRound:
    def test_equal_rounds_are_deduplicated(self):
        r1 = UnifiedRound("6-Apr", "2026-04-06", "A", "Stuart", 4, "Wing Point")
        r2 = UnifiedRound("6-Apr", "2026-04-06", "A", "Stuart", 4, "Wing Point")
        assert r1 == r2
        assert len({r1, r2}) == 1  # Set dedup

    def test_different_scores_are_not_equal(self):
        r1 = UnifiedRound("6-Apr", "2026-04-06", "A", "Stuart", 4, "Wing Point")
        r2 = UnifiedRound("6-Apr", "2026-04-06", "A", "Stuart", 8, "Wing Point")
        assert r1 != r2

    def test_different_members_are_not_equal(self):
        r1 = UnifiedRound("6-Apr", "2026-04-06", "A", "Stuart", 4, "Wing Point")
        r2 = UnifiedRound("6-Apr", "2026-04-06", "A", "Jeff", 4, "Wing Point")
        assert r1 != r2

    def test_hole_scores_defaults_to_none(self):
        assert UnifiedRound("6-Apr", "2026-04-06", "A", "Stuart", 4, "Wing Point").hole_scores is None


# ── hole-by-hole detail: only real for in-app/scanned rounds, never legacy sheet ──


class TestHoleScoresPlumbing:
    def test_legacy_round_with_empty_dict_hole_scores_has_none(self):
        """The model default (and every real writer) leaves this as {} — never
        a populated list — so it must come through as None, not a truthy {}."""
        svc = make_service()
        row = MagicMock(
            date="2026-04-06", group="A", member="Stuart", score=4, location="Wing Point", duration=None, hole_scores={}
        )

        unified = svc._legacy_round_to_unified(row)

        assert unified.hole_scores is None

    def test_legacy_round_with_populated_list_passes_through(self):
        svc = make_service()
        holes = [{"hole": 1, "quarters": 2}]
        row = MagicMock(
            date="2026-04-06",
            group="A",
            member="Stuart",
            score=4,
            location="Wing Point",
            duration=None,
            hole_scores=holes,
        )

        unified = svc._legacy_round_to_unified(row)

        assert unified.hole_scores == holes

    def test_db_result_with_real_hole_scores_passes_through(self):
        svc = make_service()
        holes = [{"hole": 1, "quarters": 2, "gross_score": 5}, {"hole": 2, "quarters": -1, "gross_score": 4}]
        result = MagicMock(player_name="Stuart", total_earnings=1.0, hole_scores=holes)
        record = MagicMock(
            completed_at="2026-04-06T12:00:00", created_at=None, course_name="Wing Point", game_duration_minutes=None
        )

        unified = svc._db_result_to_unified(result, record)

        assert unified.hole_scores == holes
        assert unified.source == "database"

    def test_db_result_with_empty_hole_scores_has_none(self):
        svc = make_service()
        result = MagicMock(player_name="Stuart", total_earnings=1.0, hole_scores=[])
        record = MagicMock(
            completed_at="2026-04-06T12:00:00", created_at=None, course_name="Wing Point", game_duration_minutes=None
        )

        unified = svc._db_result_to_unified(result, record)

        assert unified.hole_scores is None


# ── UnifiedLeaderboardEntry ───────────────────────────────────────────────────


class TestUnifiedLeaderboardEntry:
    def test_recalculate_average_basic(self):
        entry = UnifiedLeaderboardEntry(member="Stuart", quarters=30, rounds=3)
        entry.recalculate_average()
        assert entry.average == 10.0

    def test_recalculate_average_zero_rounds(self):
        entry = UnifiedLeaderboardEntry(member="Stuart", quarters=0, rounds=0)
        entry.recalculate_average()
        assert entry.average == 0.0

    def test_recalculate_average_negative_quarters(self):
        entry = UnifiedLeaderboardEntry(member="Jeff", quarters=-20, rounds=4)
        entry.recalculate_average()
        assert entry.average == -5.0

    def test_sources_is_set(self):
        entry = UnifiedLeaderboardEntry(member="Gregg")
        assert isinstance(entry.sources, set)


# ── _parse_sheet_date ─────────────────────────────────────────────────────────


class TestParseSheetDate:
    def setup_method(self):
        self.svc = make_service()

    def test_parses_valid_dd_mon_format(self):
        with patch("app.services.unified_data_service.utc_now", return_value=datetime(2026, 4, 7)):
            result = self.svc._parse_sheet_date("06-Apr")
        assert result == "2026-04-06"

    def test_invalid_format_returns_original(self):
        result = self.svc._parse_sheet_date("not-a-date")
        assert result == "not-a-date"

    def test_empty_string_returns_empty(self):
        result = self.svc._parse_sheet_date("")
        assert result == ""

    def test_future_date_shifts_to_last_year(self):
        """Dates >30 days in the future are assumed to be last year."""
        with patch("app.services.unified_data_service.utc_now", return_value=datetime(2026, 1, 5)):
            # "current date" is Jan 5 — so Dec 25 would be ~340 days in the future
            result = self.svc._parse_sheet_date("25-Dec")
        assert result == "2025-12-25"

    def test_recent_past_date_stays_current_year(self):
        with patch("app.services.unified_data_service.utc_now", return_value=datetime(2026, 4, 15)):
            result = self.svc._parse_sheet_date("10-Apr")
        assert result == "2026-04-10"

    def test_result_is_iso_format(self):
        result = self.svc._parse_sheet_date("06-Apr")
        # Should be parseable as a date or return original
        if result != "06-Apr":
            parts = result.split("-")
            assert len(parts) == 3

    def test_a_year_on_the_cell_is_not_guessed(self):
        with patch("app.services.unified_data_service.utc_now", return_value=datetime(2026, 4, 7)):
            assert self.svc._parse_sheet_date("06-Apr-2027") == "2027-04-06"
            assert self.svc._parse_sheet_date("2027-04-06") == "2027-04-06"

    def test_december_read_in_january_stays_on_the_round(self):
        """25-Dec read on 5 Jan is last year, and that year is date_sortable."""
        from app.services.spreadsheet_sync_service import RoundResult

        with patch("app.services.unified_data_service.utc_now", return_value=datetime(2026, 1, 5)):
            row = self.svc._sheet_round_to_unified(
                RoundResult("25-Dec", "A", "Stuart", 4, "Wing Point"), "primary_sheet"
            )
        assert row.date_sortable == "2025-12-25"

    def test_a_bare_date_more_than_30_days_ahead_names_the_round(self):
        """15-May has no year. Read on 1 Apr it is last May. 15-May-2026 stays 2026."""
        from app.services.spreadsheet_sync_service import RoundResult

        with patch("app.services.unified_data_service.utc_now", return_value=datetime(2026, 4, 1)):
            guessed = self.svc._sheet_round_to_unified(
                RoundResult("15-May", "A", "Stuart", 4, "Wing Point"), "primary_sheet"
            )
            explicit = self.svc._parse_sheet_date("15-May-2026")
        assert guessed.date_sortable == "2025-05-15"
        assert explicit == "2026-05-15"


# ── get_unified_leaderboard (mocked data sources) ────────────────────────────


class TestGetUnifiedLeaderboard:
    @pytest.mark.parametrize("year", [2026, 2027])
    def test_standings_match_profile_totals_for_the_current_season(self, year):
        """The list and the profile card sum the same current-season rounds.

        A database round before the first sheet date stays off both. Rounds
        after that date stay on, including the next calendar year, until the
        sheet itself moves. Incomplete rows stay out of both totals.
        """
        from app.routers.players_by_id import _history_summary

        svc = make_service()
        rows = [
            UnifiedRound("20-Jul", f"{year}-07-20", "A", "Stuart", -27, "Wing Point", source="primary_sheet"),
            UnifiedRound("30-Aug", f"{year}-08-30", "A", "Stuart", 525, "Wing Point", source="primary_sheet"),
            UnifiedRound("26-Jun", f"{year}-06-26", "A", "Stuart", -257, "Wing Point", source="database"),
            UnifiedRound("19-Jul", f"{year}-07-19", "A", "Old Player", 999, "Wing Point", source="database"),
            UnifiedRound("19-Jul", f"{year}-07-19", "A", "Old Member", 999, "Wing Point", source="member"),
            UnifiedRound("20-Jul", f"{year}-07-20", "B", "Stuart", 2, "Wing Point", source="database"),
            UnifiedRound("31-Aug", f"{year}-08-31", "A", "Stuart", 4, "Wing Point", source="member"),
            UnifiedRound("1-Jan", f"{year + 1}-01-01", "A", "Stuart", 8, "Wing Point", source="database"),
            UnifiedRound("30-Aug", f"{year}-08-30", "A", "Jeff", -10, "Wing Point", source="primary_sheet"),
            UnifiedRound("bad", "not-a-date", "A", "Bad Sheet Date", 999, "Wing Point", source="primary_sheet"),
            UnifiedRound(
                "skipped",
                "2026-08-01",
                "A",
                "Stuart",
                None,
                "Wing Point",
                source="database",
                score_eligible=False,
            ),
            UnifiedRound("bad", "2026-99-99", "A", "Bad App Date", 999, "Wing Point", source="database"),
        ]
        with patch.object(svc, "get_all_rounds", return_value=rows):
            leaderboard = {entry.member: entry for entry in svc.get_unified_leaderboard()}
            stuart = leaderboard["Stuart"]
            history = svc.get_player_history("Stuart")
            summary = _history_summary(history)
            assert (stuart.quarters, stuart.rounds) == (summary["total_quarters"], summary["scored_rounds"])
            assert (stuart.quarters, stuart.rounds, stuart.average) == (512, 5, 102.4)
            assert (stuart.best_round, stuart.worst_round) == (525, -27)
            assert stuart.sources == {"primary_sheet", "database", "member"}
            assert "Old Player" not in leaderboard
            assert leaderboard["Jeff"].quarters == -10
            assert len(history) == (6 if year == 2026 else 5)
            assert svc.get_player_history("Old Player") == []

    @pytest.mark.parametrize("sheet_date", [None, "", "not-a-date"])
    def test_scored_rounds_count_without_a_dated_sheet(self, sheet_date):
        svc = make_service()
        rows = [UnifiedRound("26-Jun", "2026-06-26", "A", "Stuart", -257, "Wing Point", source="database")]
        if sheet_date is not None:
            rows.append(UnifiedRound("bad", sheet_date, "A", "Jeff", 257, "Wing Point", source="primary_sheet"))
        with patch.object(svc, "get_all_rounds", return_value=rows):
            board = {entry.member: entry for entry in svc.get_unified_leaderboard()}
        assert board["Stuart"].quarters == -257
        if sheet_date is None:
            assert "Jeff" not in board
        else:
            assert board["Jeff"].quarters == 257

    def test_season_rounds_excludes_prior_season_and_keeps_newest_first(self):
        svc = make_service()
        rows = [
            UnifiedRound("20-Jul", "2026-07-20", "A", "Stuart", -27, "Wing Point", source="primary_sheet"),
            UnifiedRound("30-Aug", "2026-08-30", "A", "Jeff", 12, "Gold Mountain", source="primary_sheet"),
            UnifiedRound("19-Jul", "2026-07-19", "A", "Old Player", 999, "Wing Point", source="database"),
            UnifiedRound("31-Aug", "2026-08-31", "B", "Stuart", 4, "Wing Point", source="member"),
        ]
        with patch.object(svc, "get_all_rounds", return_value=rows):
            season = svc.get_season_rounds()
        assert [(r.date_sortable, r.member) for r in season] == [
            ("2026-08-31", "Stuart"),
            ("2026-08-30", "Jeff"),
            ("2026-07-20", "Stuart"),
        ]

    def test_first_writer_pause_keeps_the_legacy_sheet_season(self):
        svc = make_service()
        row = MagicMock()
        row.value = {"mode": "paused", "reader_mode": "legacy", "epoch": 2}
        svc._db.get.return_value = row
        rows = [
            UnifiedRound("20-Jul", "2026-07-20", "A", "Stuart", -27, "Wing Point", source="primary_sheet"),
            UnifiedRound("9-Apr", "2026-04-09", "A", "Stuart", -4, "Wing Point", source="database"),
        ]
        with patch.object(svc, "get_all_rounds", return_value=rows):
            season = [(r.date_sortable, r.member) for r in svc.get_season_rounds()]
        assert season == [("2026-07-20", "Stuart")]

    def test_recovery_pause_uses_the_july_june_season(self):
        """Season 2026 is 2026-2027: 20 Jul 2026 through the following June."""
        svc = make_service()
        row = MagicMock()
        row.value = {"mode": "paused", "reader_mode": "canonical", "season": 2026, "epoch": 3}
        svc._db.get.return_value = row
        rows = [
            UnifiedRound("20-Jul", "2026-07-20", "A", "Stuart", -27, "Wing Point", source="primary_sheet"),
            UnifiedRound("9-Apr", "2026-04-09", "A", "Stuart", -4, "Wing Point", source="database"),
            UnifiedRound("1-Jan", "2025-01-01", "A", "Stuart", 9, "Wing Point", source="database"),
            UnifiedRound("15-Jan", "2027-01-15", "A", "Stuart", 3, "Wing Point", source="database"),
            UnifiedRound("1-Aug", "2027-08-01", "A", "Stuart", 8, "Wing Point", source="database"),
        ]
        with patch.object(svc, "get_all_rounds", return_value=rows):
            season = sorted(r.date_sortable for r in svc.get_season_rounds())
        assert season == ["2026-07-20", "2027-01-15"]

    def test_a_later_season_is_not_the_open_sheet(self):
        svc = make_service()
        rows = [
            UnifiedRound("20-Jul", "2026-07-20", "A", "Stuart", -27, "Wing Point", source="primary_sheet"),
            UnifiedRound("1-Aug", "2027-08-01", "A", "Stuart", 9, "Wing Point", source="primary_sheet"),
            UnifiedRound("1-Feb", "2028-02-01", "A", "Stuart", 3, "Wing Point", source="database"),
        ]
        with patch.object(svc, "get_all_rounds", return_value=rows):
            season = [r.date_sortable for r in svc.get_season_rounds()]
        assert season == ["2026-07-20"]

    def test_season_rounds_empty_without_sheet_start(self):
        svc = make_service()
        rows = [UnifiedRound("26-Jun", "2026-06-26", "A", "Stuart", -257, "Wing Point", source="database")]
        with patch.object(svc, "get_all_rounds", return_value=rows):
            assert svc.get_season_rounds() == []

    def test_live_fetch_skips_writable_sheet(self):
        """Prior-season writable copy must not be merged into season-of-record data."""
        svc = make_service()
        svc.primary_sheet = MagicMock()
        svc.primary_sheet.get_all_rounds.return_value = []
        svc._db = MagicMock()
        svc._db.get.return_value = None
        # Would fail AttributeError if code still called writable_sheet
        assert not hasattr(svc, "writable_sheet")
        rounds = svc.get_all_rounds(include_database=False, use_sheet_cache=False)
        assert rounds == []
        svc.primary_sheet.get_all_rounds.assert_called_once()


def test_writable_sheet_is_season_primary():
    """App→sheet writes must target the same 2026-27 workbook as reads."""
    from app.services.spreadsheet_sync_service import PRIMARY_SHEET_ID, WRITABLE_SHEET_ID

    assert WRITABLE_SHEET_ID == PRIMARY_SHEET_ID
    assert PRIMARY_SHEET_ID == "141s8V_UACdBc8Xg17W0UhWxd08BMbEImkXOSPa66RfQ"


# ── sheet is authority: app/member copies of a sheet round are dropped ────────


def _r(day, member, score, source, game, group="A", holes=None):
    return UnifiedRound(
        day[5:], day, group, member, score, "Wing Point", source=source, game_key=game, hole_scores=holes
    )


class TestSheetAuthorityDedup:
    def test_app_round_finished_later_with_scan_errors_is_dropped(self):
        """Prod 2026-10-14: app round dated by completion (10-14) with totals off
        by 8 duplicated the 10-12 sheet round for the same group."""
        holes = [{"hole": 1, "quarters": 2}]
        rounds = [
            _r("2026-10-12", "Steve Sutorius", 126, "primary_sheet", ("s", 1)),
            _r("2026-10-12", "Tyson Thielman", -58, "primary_sheet", ("s", 1)),
            _r("2026-10-14", "Steve Sutorius", 118, "database", ("db", 7), holes=holes),
            _r("2026-10-14", "tyson thielman ", -50, "database", ("db", 7)),
        ]

        kept = UnifiedDataService._drop_sheet_duplicates(rounds)

        assert [(r.member, r.score, r.source) for r in kept] == [
            ("Steve Sutorius", 126, "primary_sheet"),
            ("Tyson Thielman", -58, "primary_sheet"),
        ]
        # Approximate score suppression is not proof of card/hole identity.
        assert kept[0].hole_scores is None
        assert kept[0].game_id is None

    def test_member_post_with_same_totals_but_a_misspelled_name_is_dropped(self):
        rounds = [
            _r("2026-10-06", "Brett Hodus", 40, "primary_sheet", ("s", 1), group="B"),
            _r("2026-10-06", "Aaron Foster", -40, "primary_sheet", ("s", 1), group="B"),
            _r("2026-10-06", "Bret Hodus", 40, "member", ("m", 1), group=""),
            _r("2026-10-06", "Aaron Foster", -40, "member", ("m", 1), group=""),
        ]

        kept = UnifiedDataService._drop_sheet_duplicates(rounds)

        assert {r.source for r in kept} == {"primary_sheet"}
        assert len(kept) == 2

    def test_app_round_not_on_the_sheet_is_kept(self):
        rounds = [
            _r("2026-10-12", "Steve Sutorius", 126, "primary_sheet", ("s", 1)),
            _r("2026-10-12", "Tyson Thielman", -126, "primary_sheet", ("s", 1)),
            _r("2026-10-14", "Steve Sutorius", 30, "database", ("db", 7)),
            _r("2026-10-14", "Jeff Green", -30, "database", ("db", 7)),
        ]

        assert len(UnifiedDataService._drop_sheet_duplicates(rounds)) == 4

    def test_same_group_a_week_and_more_apart_is_kept(self):
        rounds = [
            _r("2026-10-01", "Steve Sutorius", 10, "primary_sheet", ("s", 1)),
            _r("2026-10-01", "Tyson Thielman", -10, "primary_sheet", ("s", 1)),
            _r("2026-10-14", "Steve Sutorius", 20, "database", ("db", 7)),
            _r("2026-10-14", "Tyson Thielman", -20, "database", ("db", 7)),
        ]

        assert len(UnifiedDataService._drop_sheet_duplicates(rounds)) == 4


def test_member_post_without_group_or_location_still_serializes():
    """A member post with no group/location 500'd every round-detail endpoint."""
    svc = make_service()
    row = MagicMock(
        date="2026-10-06", group=None, member="Kyle Hurt", score=-24, location=None, duration=None, hole_scores={}
    )

    unified = svc._legacy_round_to_unified(row)

    assert (unified.group, unified.location) == ("", "")


def test_exact_player_copy_does_not_bypass_whole_game_identity():
    from app.services.unified_data_service import _keep_first

    holes = [{"hole": 1, "quarters": 2}]
    rounds: dict = {}
    _keep_first(rounds, _r("2026-10-12", "Steve Sutorius", 126, "primary_sheet", ("s", 1)))
    _keep_first(rounds, _r("2026-10-12", "Steve Sutorius", 126, "database", ("db", 7), holes=holes))

    assert [(r.source, r.hole_scores) for r in rounds.values()] == [("primary_sheet", None), ("database", holes)]


def test_misspelled_app_name_suppresses_totals_without_guessing_hole_identity():
    holes = [{"hole": 1, "quarters": 2}]
    rounds = [
        _r("2026-10-12", "Brett Hodus", 40, "primary_sheet", ("s", 1)),
        _r("2026-10-12", "Aaron Foster", -40, "primary_sheet", ("s", 1)),
        _r("2026-10-12", "Bret Hodus", 40, "database", ("db", 7), holes=holes),
        _r("2026-10-12", "Aaron Foster", -40, "database", ("db", 7)),
    ]

    kept = UnifiedDataService._drop_sheet_duplicates(rounds)

    assert kept[0].member == "Brett Hodus" and kept[0].hole_scores is None
    assert len(kept) == 2
