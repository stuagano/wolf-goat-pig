"""Prior-season workbook rows sit beside the live sheet and stay out of this season."""

import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.services import historical_import
from app.services.historical_import import parse_details, parse_wide_season
from app.services.unified_data_service import UnifiedDataService

WIDE = [
    ("Totals Avg Date", "Jeff", "Jeff Green", "Greg"),
    ("Totals", 10, 20, 30),
    ("2018-06-17", 8, None, -4),
    ("2018-06-17", None, 12.0, None),
    ("2018-06-18", 1.5, 3, None),
]

DETAILS = [
    ("Date", "Group", "Member", "Score", "Location", "Settled By", "", "Date"),
    ("2020-08-01", "B", "Jeff G", 10, "Wing Point", "Goldy", "", "1999-01-01"),
    ("2020-08-01", "B", "Jeff Green", 4.5, "Wing Point", "", "", None),
    ("not a date", "A", "Bob", 1, "Wing Point", "", "", None),
]


def test_wide_matrix_groups_a_repeated_date_in_file_order():
    rows = parse_wide_season(WIDE, season="2017-2018")
    assert [(row["date"], row["group"], row["member"], row["score"]) for row in rows] == [
        ("2018-06-17", "A", "Jeff", 8),
        ("2018-06-17", "A", "Greg", -4),
        ("2018-06-17", "B", "Jeff Green", 12),
        ("2018-06-18", "A", "Jeff Green", 3),
    ]


def test_two_balanced_foursomes_under_one_group_letter_stay_separate():
    scores = [-78, 134, -30, -26, 2, -74, 178, -106]
    names = ["Andrew", "Tyson", "Patrick", "Clay", "Jeff Green", "Kevin", "Allen", "Steve"]
    rows = [("Date", "Group", "Member", "Score", "Location")]
    rows.extend(("2024-06-16", "A", name, score, "Wing Point") for name, score in zip(names, scores, strict=True))
    rows.append(("2024-06-16", "A", "Copied", 0, "Wing Point"))
    # A fifth score that copies the fourth stays on the same card.
    prefix = [("Date", "Group", "Member", "Score", "Location"), ("2024-06-16", "B", "A", 1, "Wing Point")]
    prefix.extend(("2024-06-16", "B", f"P{index}", score, "Wing Point") for index, score in enumerate([2, 3, -6, -6]))
    parsed = parse_details([*rows[:5], *prefix[1:]], season="2023-2024")
    assert [row["group"] for row in parsed] == ["A", "A", "A", "A", "B", "B", "B", "B", "B"]
    split = parse_details(rows[:-1], season="2023-2024")
    assert [row["group"] for row in split] == ["A", "A", "A", "A", "A2", "A2", "A2", "A2"]


def test_details_uses_the_first_header_and_skips_a_fractional_score():
    rows = parse_details(DETAILS, season="2020-2021")
    assert rows == [
        {
            "date": "2020-08-01",
            "group": "B",
            "member": "Jeff G",
            "score": 10,
            "location": "Wing Point",
            "season": "2020-2021",
        }
    ]


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    archive = Path(tmp_path) / "historical_rounds.json"
    archive.write_text(
        json.dumps(
            [
                {
                    "date": "2018-06-17",
                    "group": "A",
                    "member": "Jeff",
                    "score": 8,
                    "location": "",
                    "season": "2017-2018",
                },
                {
                    "date": "2026-04-09",
                    "group": "A",
                    "member": "Jeff Green",
                    "score": -132,
                    "location": "Wing Point",
                    "season": "2025-2026",
                },
                {
                    "date": "2026-04-09",
                    "group": "B",
                    "member": "Stuart Gano",
                    "score": -118,
                    "location": "Wing Point",
                    "season": "2025-2026",
                },
                {
                    "date": "2026-07-20",
                    "group": "A",
                    "member": "Allen Avery",
                    "score": -45,
                    "location": "Wing Point",
                    "season": "2025-2026",
                },
            ]
        )
    )
    monkeypatch.setattr(historical_import, "ARCHIVE_PATH", archive)
    monkeypatch.setenv("IMPORT_HISTORICAL_ROUNDS", "1")
    session.add(
        models.LegacyRound(
            date="2026-07-20",
            group="A",
            member="Allen Avery",
            score=-45,
            location="Wing Point",
            source="primary_sheet",
            status="attested",
            synced_at="2026-07-20T00:00:00",
            created_at="2026-07-20T00:00:00",
        )
    )
    record = models.GameRecord(
        game_id="apr9",
        course_name="Wing Point",
        completed_at="2026-04-09T15:00:00",
        created_at="2026-04-09T15:00:00",
        player_count=1,
    )
    session.add(record)
    session.flush()
    session.add(
        models.GamePlayerResult(
            game_record_id=record.id,
            player_name="Jeff",
            total_earnings=-132,
            created_at="2026-04-09T15:00:00",
        )
    )
    session.add(
        models.PlayerProfile(
            name="Jeff Green",
            legacy_name="Jeff Green",
            handicap=10,
            is_active=1,
            is_ai=0,
            created_at="2026-01-01T00:00:00",
        )
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()


def test_loader_keeps_the_live_sheet_and_skips_copies(db):
    first = historical_import.ensure_historical_rounds(db)
    assert first == {"status": "loaded", "rows": 2}
    stored = db.query(models.LegacyRound).filter(models.LegacyRound.source == "historical_sheet").all()
    assert {(row.date, row.member, row.score) for row in stored} == {
        ("2018-06-17", "Jeff", 8),
        ("2026-04-09", "Stuart Gano", -118),
    }
    live = db.query(models.LegacyRound).filter(models.LegacyRound.source == "primary_sheet").one()
    assert (live.member, live.score) == ("Allen Avery", -45)
    assert historical_import.ensure_historical_rounds(db) == {"status": "unchanged", "rows": 2}

    shown = UnifiedDataService(db).display_rounds(UnifiedDataService(db).get_all_rounds())
    assert any(row.member == "Jeff" and row.source == "historical_sheet" for row in shown)
    assert not any(row.member == "Jeff Green" and row.source == "historical_sheet" for row in shown)

    season = UnifiedDataService(db).get_unified_leaderboard()
    assert {row.member: row.quarters for row in season} == {"Allen Avery": -45}
    everyone = UnifiedDataService(db).get_all_rounds()
    assert any(row.date_sortable == "2018-06-17" and row.member == "Jeff" for row in everyone)
    from app.routers.spreadsheet_sync import get_spreadsheet_leaderboard

    sheet_board = {row.member: row.quarters for row in get_spreadsheet_leaderboard(db)}
    assert sheet_board == {"Allen Avery": -45}


def test_a_moved_sheet_boundary_drops_rows_that_fall_inside_the_season(db):
    historical_import.ARCHIVE_PATH.write_text(
        json.dumps(
            [
                {
                    "date": "2026-07-19",
                    "group": "A",
                    "member": "Allen Avery",
                    "score": -20,
                    "location": "Wing Point",
                    "season": "2025-2026",
                }
            ]
        )
    )
    assert historical_import.ensure_historical_rounds(db)["rows"] == 1
    db.add(
        models.LegacyRound(
            date="2026-07-19",
            group="B",
            member="Terry Fuerst",
            score=59,
            location="Wing Point",
            source="primary_sheet",
            status="attested",
            synced_at="2026-07-19T00:00:00",
            created_at="2026-07-19T00:00:00",
        )
    )
    db.commit()
    assert historical_import.ensure_historical_rounds(db)["status"] == "loaded"
    db.expire_all()
    stored = db.query(models.LegacyRound).filter(models.LegacyRound.source == "historical_sheet").all()
    assert stored == []


def test_missing_sheet_boundary_does_not_treat_the_archive_as_the_season(db):
    db.query(models.LegacyRound).filter(models.LegacyRound.source == "primary_sheet").delete()
    db.commit()
    historical_import.ensure_historical_rounds(db)
    db.expire_all()
    board = {row.member: row.quarters for row in UnifiedDataService(db).get_unified_leaderboard()}
    assert "Jeff" not in board
    assert board == {"Jeff Green": -132}
    assert any(row.date_sortable == "2018-06-17" for row in UnifiedDataService(db).get_all_rounds())


def test_scorecard_scan_date_suppresses_the_archive_copy(db):
    historical_import.ARCHIVE_PATH.write_text(
        json.dumps(
            [
                {
                    "date": "2026-06-16",
                    "group": "A",
                    "member": "Stuart Gano",
                    "score": -47,
                    "location": "Wing Point",
                    "season": "2025-2026",
                }
            ]
        )
    )
    record = models.GameRecord(
        game_id="scan-1",
        course_name="Wing Point",
        completed_at="2026-10-19T18:00:00",
        created_at="2026-06-16T12:00:00",
        player_count=1,
        game_settings={},
    )
    db.add(record)
    db.flush()
    db.add(
        models.GameStateModel(
            game_id=record.game_id,
            state={"source": "scorecard_scan"},
            created_at="2026-06-16T12:00:00",
            updated_at="2026-10-19T18:00:00",
        )
    )
    db.add(
        models.GamePlayerResult(
            game_record_id=record.id,
            player_name="Stuart Gano",
            total_earnings=-47,
            created_at="2026-10-19T18:00:00",
        )
    )
    db.commit()
    assert historical_import.ensure_historical_rounds(db)["rows"] == 0


# Foursomes in the checked-in archive. The season ledger matches these except
# 2021-2022 (ledger 168), 2023-2024 (ledger 193; 16 Jun 2024 is two games under
# one group letter), 2024-2025 (ledger 268), and 2025-2026 (ledger 303).
LEDGER_GAMES = {
    "2017-2018": 119,
    "2018-2019": 127,
    "2019-2020": 134,
    "2020-2021": 167,
    "2021-2022": 182,
    "2022-2023": 154,
    "2023-2024": 194,
    "2024-2025": 267,
    "2025-2026": 332,
}


def test_checked_in_archive_stops_before_the_live_sheet():
    rows = json.loads(historical_import.ARCHIVE_PATH.read_text())
    assert rows
    assert max(row["date"] for row in rows) < "2026-07-20"
    games = {(row["season"], row["date"], row["group"]) for row in rows}
    counts = {season: sum(1 for item in games if item[0] == season) for season in LEDGER_GAMES}
    assert counts == LEDGER_GAMES
    members = {row["member"] for row in rows}
    assert "Jeff" in members and "Jeff Green" in members


def test_wide_matrix_skips_the_pigeons_subtotal_column():
    rows = parse_wide_season(
        [
            ("Totals Avg Date", "Jeff", "Pigeons", "Greg"),
            ("Totals", 10, 20, 30),
            ("2018-06-17", 8, 54, -4),
        ],
        season="2017-2018",
    )
    assert [(row["date"], row["member"], row["score"]) for row in rows] == [
        ("2018-06-17", "Jeff", 8),
        ("2018-06-17", "Greg", -4),
    ]


def test_details_skips_a_pigeons_row():
    rows = parse_details(
        [
            ("Date", "Group", "Member", "Score", "Location"),
            ("2020-08-01", "B", "Jeff G", 10, "Wing Point"),
            ("2020-08-01", "B", "Pigeons", -10, "Wing Point"),
        ],
        season="2020-2021",
    )
    assert [row["member"] for row in rows] == ["Jeff G"]


def test_checked_in_archive_has_no_pigeons_member():
    rows = json.loads(historical_import.ARCHIVE_PATH.read_text())
    assert rows
    assert all(row["member"].strip().casefold() != "pigeons" for row in rows)


# Games whose scores do not sum to zero once the Pigeons subtotal rows are out.
# 2017-06-25, 2017-11-25, 2018-01-14 A, 2018-02-11, 2018-02-24, 2018-03-04, and
# 2018-06-17 B were already unbalanced with Pigeons included. On 2018-01-14 B
# and 2018-06-10 B the guest's points exist only under "Pigeons", so those
# foursomes no longer balance by design; the day of 2018-01-14 still nets zero
# across its two groups.
UNBALANCED_GAMES = {
    ("2017-06-25", "A", ""): 1,
    ("2017-11-25", "A", ""): 94,
    ("2018-01-14", "A", ""): 72,
    ("2018-01-14", "B", ""): -72,
    ("2018-02-11", "A", ""): 20,
    ("2018-02-24", "A", ""): 24,
    ("2018-03-04", "A", ""): -24,
    ("2018-06-10", "B", ""): 88,
    ("2018-06-17", "B", ""): -2,
}


def test_checked_in_archive_games_sum_to_zero_without_pigeons():
    rows = json.loads(historical_import.ARCHIVE_PATH.read_text())
    totals: dict[tuple, int] = {}
    for row in rows:
        key = (row["date"], row["group"], row["location"])
        totals[key] = totals.get(key, 0) + row["score"]
    unbalanced = {key: total for key, total in totals.items() if total != 0}
    assert unbalanced == UNBALANCED_GAMES
    games_2019 = {(row["date"], row["group"]) for row in rows if row["season"] == "2019-2020"}
    assert len(games_2019) == 134


def test_loader_scrubs_stored_pigeons_rows_idempotently(db):
    assert historical_import.ensure_historical_rounds(db) == {"status": "loaded", "rows": 2}
    # Rows stored by an older import, behind a marker that already matches.
    for member, source, day in (
        ("Pigeons", "historical_sheet", "2019-08-01"),
        (" pigeons", "historical_sheet", "2019-08-01"),
        ("Pigeons", "primary_sheet", "2026-07-21"),
    ):
        db.add(
            models.LegacyRound(
                date=day,
                group="A",
                member=member,
                score=-88,
                location="",
                source=source,
                status="attested",
                synced_at="2026-07-20T00:00:00",
                created_at="2026-07-20T00:00:00",
            )
        )
    db.commit()
    assert historical_import.ensure_historical_rounds(db)["status"] == "unchanged"
    assert historical_import.ensure_historical_rounds(db)["status"] == "unchanged"
    db.expire_all()
    stored = db.query(models.LegacyRound).filter(models.LegacyRound.source == "historical_sheet").all()
    assert all(row.member.strip().casefold() != "pigeons" for row in stored)
    assert {(row.date, row.member, row.score) for row in stored} == {
        ("2018-06-17", "Jeff", 8),
        ("2026-04-09", "Stuart Gano", -118),
    }
    # The subtotal name on another source is not the importer's to delete.
    live = db.query(models.LegacyRound).filter(models.LegacyRound.source == "primary_sheet").all()
    assert {(row.member, row.score) for row in live} == {("Allen Avery", -45), ("Pigeons", -88)}
