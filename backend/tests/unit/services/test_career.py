"""Career page: season rows, streaks, extreme games, identity, and archive facts."""

import json
from datetime import date
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import get_db
from app.routers import unified_data
from app.services.all_time_leaderboard import leaderboard_from_labeled
from app.services.career import career_from_labeled
from app.services.member_aliases import ARCHIVE_NAME_ALIASES
from app.services.season_card import ARCHIVE_PATH, CURRENT_SEASON, SeasonBounds, season_name

BOUNDS = SeasonBounds(date(2026, 7, 20), None, CURRENT_SEASON)


def _round(day: str, member: str, score: float, player_id: int | None = None, group: str = "A"):
    return SimpleNamespace(
        date_sortable=day,
        member=member,
        score=score,
        source="historical_sheet",
        player_id=player_id,
        score_eligible=True,
        group=group,
        location="",
    )


def _labeled(*rows: tuple[str, str, str, float]) -> list:
    return [(season, _round(day, member, score)) for season, day, member, score in rows]


def test_season_rows_cumulative_rank_and_titles():
    labeled = _labeled(
        ("2024-2025", "2024-08-01", "Steve Sutorius", 30),
        ("2024-2025", "2024-08-01", "Brett Saks", 10),
        ("2024-2025", "2024-08-08", "Steve Sutorius", -10),
        ("2025-2026", "2025-08-01", "Steve Sutorius", 40),
        ("2025-2026", "2025-08-01", "Brett Saks", 5),
        ("2026-2027", "2026-08-01", "Steve Sutorius", 7),
        ("2026-2027", "2026-08-01", "Brett Saks", 50),
    )
    result = career_from_labeled(labeled, "Steve Sutorius", CURRENT_SEASON)
    assert result["member"] == "Steve Sutorius"
    assert result["player_id"] is None
    assert (result["total_quarters"], result["games_played"], result["seasons_played"]) == (67, 4, 3)
    assert result["average_per_game"] == 67 / 4
    assert result["titles"] == ["2024-2025", "2025-2026"]
    assert result["best_season"] == {"season": "2025-2026", "quarters": 40}
    rows = result["seasons"]
    assert [row["season"] for row in rows] == ["2024-2025", "2025-2026", "2026-2027"]
    assert [row["cumulative_quarters"] for row in rows] == [20, 60, 67]
    assert rows[0]["rank"] == 1 and rows[0]["title"] is True and rows[0]["field_size"] == 2
    assert rows[2]["rank"] == 2 and rows[2]["title"] is False  # the open season is never a title


def test_shared_season_total_shares_the_rank_and_title():
    labeled = _labeled(
        ("2025-2026", "2025-08-01", "Steve Sutorius", 10),
        ("2025-2026", "2025-08-01", "Brett Saks", 10),
        ("2025-2026", "2025-08-02", "Allen Avery", 4),
    )
    steve = career_from_labeled(labeled, "Steve Sutorius", CURRENT_SEASON)
    brett = career_from_labeled(labeled, "Brett Saks", CURRENT_SEASON)
    assert steve["titles"] == brett["titles"] == ["2025-2026"]
    assert steve["seasons"][0]["rank"] == brett["seasons"][0]["rank"] == 1
    assert steve["seasons"][0]["tied"] is True


def test_streaks_zero_games_and_season_boundaries():
    """A run spans seasons; an even game ends both kinds of run."""
    labeled = _labeled(
        ("2024-2025", "2024-08-01", "Terry Fuerst", 5),
        ("2024-2025", "2024-08-08", "Terry Fuerst", 3),
        ("2025-2026", "2025-08-01", "Terry Fuerst", 1),  # third win, across the boundary
        ("2025-2026", "2025-08-08", "Terry Fuerst", 0),  # even: both runs end
        ("2025-2026", "2025-08-15", "Terry Fuerst", -2),
        ("2025-2026", "2025-08-22", "Terry Fuerst", -4),
    )
    streaks = career_from_labeled(labeled, "Terry Fuerst", CURRENT_SEASON)["streaks"]
    assert streaks == {"longest_win": 3, "longest_losing": 2, "current_type": "loss", "current_length": 2}


def test_current_streak_is_none_after_an_even_game():
    labeled = _labeled(
        ("2025-2026", "2025-08-01", "Terry Fuerst", 5),
        ("2025-2026", "2025-08-08", "Terry Fuerst", 0),
    )
    streaks = career_from_labeled(labeled, "Terry Fuerst", CURRENT_SEASON)["streaks"]
    assert streaks == {"longest_win": 1, "longest_losing": 0, "current_type": None, "current_length": 0}


def test_best_and_worst_game_ties_go_to_the_earliest_date():
    labeled = _labeled(
        ("2024-2025", "2024-08-08", "Terry Fuerst", 12),
        ("2024-2025", "2024-08-01", "Terry Fuerst", 12),  # same score, earlier day
        ("2024-2025", "2024-08-15", "Terry Fuerst", -9),
        ("2025-2026", "2025-08-01", "Terry Fuerst", -9),  # same score, later season
    )
    result = career_from_labeled(labeled, "Terry Fuerst", CURRENT_SEASON)
    assert result["best_game"] == {"quarters": 12, "date": "2024-08-01", "season": "2024-2025"}
    assert result["worst_game"] == {"quarters": -9, "date": "2024-08-15", "season": "2024-2025"}


def test_same_day_games_stay_separate():
    """Two games on one date (group A and B) are two streak steps, not one."""
    labeled = [
        ("2025-2026", _round("2025-08-01", "Terry Fuerst", 5, group="A")),
        ("2025-2026", _round("2025-08-01", "Terry Fuerst", -2, group="B")),
        ("2025-2026", _round("2025-08-08", "Terry Fuerst", 1, group="A")),
    ]
    result = career_from_labeled(labeled, "Terry Fuerst", CURRENT_SEASON)
    assert result["streaks"]["longest_win"] == 1
    assert result["streaks"]["longest_losing"] == 1


def test_alias_rollup_and_profile_id():
    """Rows reaching one profile by id or by the alias index share a career."""
    index = {"terry fuerst": 5}
    labeled = [
        ("2017-2018", _round("2017-06-21", "Terry", 10, player_id=5)),
        ("2018-2019", _round("2018-06-23", "Terry Fuerst", 4)),
    ]
    # Names resolve like the rivalries endpoint: the merged display name.
    result = career_from_labeled(labeled, "Terry Fuerst", CURRENT_SEASON, index=index)
    assert result["member"] == "Terry Fuerst"
    assert result["player_id"] == 5
    assert (result["total_quarters"], result["games_played"]) == (14, 2)


def test_bare_ambiguous_names_stay_separate():
    labeled = _labeled(
        ("2017-2018", "2017-06-21", "Bill", 10),
        ("2017-2018", "2017-06-21", "Bill Ackerley", 5),
    )
    bill = career_from_labeled(labeled, "Bill", CURRENT_SEASON)
    ackerley = career_from_labeled(labeled, "Bill Ackerley", CURRENT_SEASON)
    assert (bill["total_quarters"], bill["games_played"]) == (10, 1)
    assert (ackerley["total_quarters"], ackerley["games_played"]) == (5, 1)


def test_pigeons_is_never_a_player_and_never_in_the_field():
    labeled = _labeled(
        ("2017-2018", "2017-06-21", "Pigeons", 100),
        ("2017-2018", "2017-06-21", "Terry Fuerst", 10),
    )
    assert career_from_labeled(labeled, "Pigeons", CURRENT_SEASON) is None
    terry = career_from_labeled(labeled, "Terry Fuerst", CURRENT_SEASON)
    assert terry["seasons"][0]["field_size"] == 1


def test_unknown_player_returns_none():
    labeled = _labeled(("2017-2018", "2017-06-21", "Terry Fuerst", 10))
    assert career_from_labeled(labeled, "Nobody", CURRENT_SEASON) is None


def test_career_totals_match_the_all_time_leaderboard():
    labeled = _labeled(
        ("2024-2025", "2024-08-01", "Steve Sutorius", 30),
        ("2024-2025", "2024-08-01", "Brett Saks", 10),
        ("2025-2026", "2025-08-01", "Steve Sutorius", 40),
        ("2025-2026", "2025-08-01", "Brett Saks", -5),
        ("2026-2027", "2026-08-01", "Brett Saks", 50),
    )
    board = {p["member"]: p for p in leaderboard_from_labeled(labeled, CURRENT_SEASON, min_games=0)["players"]}
    for member, entry in board.items():
        result = career_from_labeled(labeled, member, CURRENT_SEASON)
        assert result["total_quarters"] == entry["total_quarters"]
        assert result["games_played"] == entry["games_played"]
        assert result["seasons_played"] == entry["seasons_played"]
        assert result["titles"] == entry["titles"]
        assert result["best_season"] == (None if entry["best_season"] is None else dict(entry["best_season"]))


def _profile(db: Session, name: str) -> models.PlayerProfile:
    player = models.PlayerProfile(
        name=name,
        legacy_name=name,
        handicap=10,
        is_active=1,
        is_ai=0,
        created_at="2026-01-01T00:00:00",
    )
    db.add(player)
    db.flush()
    return player


def _legacy(db: Session, day: str, member: str, score: int, source: str) -> None:
    db.add(
        models.LegacyRound(
            date=day,
            group="A",
            member=member,
            score=score,
            location="Wing Point",
            source=source,
            status="attested",
            synced_at="2026-07-20T00:00:00",
            created_at="2026-07-20T00:00:00",
        )
    )


def _client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    app = FastAPI()
    app.include_router(unified_data.router)
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app), db


def test_career_endpoint():
    client, db = _client()
    steve = _profile(db, "Steve Sutorius")
    _profile(db, "Terry Fuerst")
    _legacy(db, "2017-06-21", "Terry", 10, "historical_sheet")
    _legacy(db, "2017-06-28", "Terry", 4, "historical_sheet")
    _legacy(db, "2025-08-01", "Steve S", 40, "historical_sheet")
    _legacy(db, "2026-07-20", "Steve Sutorius", -5, "primary_sheet")
    db.commit()

    body = client.get("/data/careers/Terry Fuerst").json()
    assert body["member"] == "Terry Fuerst"
    assert (body["total_quarters"], body["games_played"], body["seasons_played"]) == (14, 2, 1)
    assert body["titles"] == ["2017-2018"]
    assert body["streaks"]["longest_win"] == 2
    assert body["best_game"]["quarters"] == 10

    steve_body = client.get("/data/careers/Steve Sutorius").json()
    assert steve_body["player_id"] == steve.id
    # 40 from the archive plus -5 from the live sheet, never double counted.
    assert (steve_body["total_quarters"], steve_body["games_played"]) == (35, 2)
    assert steve_body["streaks"] == {"longest_win": 1, "longest_losing": 1, "current_type": "loss", "current_length": 1}

    assert client.get("/data/careers/Nobody").status_code == 404


def test_archive_career_facts():
    """Checked-in archive: Terry's streak, Stuart's extremes, Sutorius's best season.

    Tolerant bounds: name linking can shift totals by a few quarters.
    """
    rows = json.loads(ARCHIVE_PATH.read_text())
    labeled = []
    for row in rows:
        raw = _round(row["date"], row["member"], row["score"], group=row.get("group") or "A")
        member = ARCHIVE_NAME_ALIASES.get(row["member"].strip().casefold(), row["member"])
        labeled.append(
            (season_name(raw, BOUNDS), _round(row["date"], member, row["score"], group=row.get("group") or "A"))
        )

    terry = career_from_labeled(labeled, "Terry Fuerst", CURRENT_SEASON)
    assert 14 <= terry["streaks"]["longest_win"] <= 16
    assert 430 <= terry["games_played"] <= 445
    assert terry["seasons_played"] == 9
    board = leaderboard_from_labeled(labeled, CURRENT_SEASON, min_games=0)

    stuart = career_from_labeled(labeled, "Stuart Gano", CURRENT_SEASON)
    assert stuart["best_game"]["date"] == "2026-05-08"
    assert 700 <= stuart["best_game"]["quarters"] <= 730
    worst_season = min(stuart["seasons"], key=lambda row: row["quarters"])
    assert worst_season["season"] == "2025-2026"
    assert -3050 <= worst_season["quarters"] <= -2800

    best_ever = max(
        (career_from_labeled(labeled, p["member"], CURRENT_SEASON)["best_season"] for p in board["players"]),
        key=lambda row: row["quarters"],
    )
    steve = career_from_labeled(labeled, "Steve Sutorius", CURRENT_SEASON)
    assert best_ever == steve["best_season"]
    assert steve["best_season"]["season"] == "2025-2026"
    assert 3400 <= steve["best_season"]["quarters"] <= 3600

    # Career totals match the all-time leaderboard for every player.
    for entry in board["players"]:
        result = career_from_labeled(labeled, entry["member"], CURRENT_SEASON)
        assert result["total_quarters"] == entry["total_quarters"]
        assert result["games_played"] == entry["games_played"]
