"""All-time leaderboard: identity roll-up, titles, filters, and archive facts."""

import json
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import get_db
from app.routers import unified_data
from app.services.all_time_leaderboard import leaderboard_from_labeled
from app.services.member_aliases import ARCHIVE_NAME_ALIASES
from app.services.season_card import ARCHIVE_PATH, CURRENT_SEASON, SeasonBounds, season_name

BOUNDS = SeasonBounds(date(2026, 7, 20), None, CURRENT_SEASON)


def _round(day: str, member: str, score: float, player_id: int | None = None, source: str = "historical_sheet"):
    return SimpleNamespace(
        date_sortable=day,
        member=member,
        score=score,
        source=source,
        player_id=player_id,
        score_eligible=True,
    )


def _labeled(*rows: tuple[str, str, float]) -> list:
    return [(season, _round(day, member, score)) for season, day, member, score in rows]


def test_linked_rows_roll_up_to_one_identity():
    """The same profile reached by id or by the alias index is one player."""
    index = {"terry fuerst": 5}
    labeled = [
        ("2017-2018", _round("2017-06-21", "Terry Fuerst", 10, player_id=5)),
        ("2018-2019", _round("2018-06-23", "Terry Fuerst", 4)),
        ("2018-2019", _round("2018-07-01", "Terry Fuerst", -2)),
    ]
    result = leaderboard_from_labeled(labeled, CURRENT_SEASON, min_games=0, index=index)
    assert len(result["players"]) == 1
    terry = result["players"][0]
    assert terry["member"] == "Terry Fuerst"
    assert terry["player_id"] == 5
    assert (terry["total_quarters"], terry["games_played"], terry["seasons_played"]) == (12, 3, 2)


def test_pigeons_and_empty_names_never_appear():
    labeled = [
        ("2017-2018", _round("2017-06-21", "Pigeons", 100)),
        ("2017-2018", _round("2017-06-21", "pigeons", 50)),
        ("2017-2018", _round("2017-06-21", "", 25)),
        ("2017-2018", _round("2017-06-21", "Terry Fuerst", 10)),
    ]
    result = leaderboard_from_labeled(labeled, CURRENT_SEASON, min_games=0)
    assert [p["member"] for p in result["players"]] == ["Terry Fuerst"]


def test_bare_ambiguous_names_stay_separate():
    """Bill, Paul, Bob, Jeff, Scott, and X are guests, not roster members."""
    labeled = _labeled(
        ("2017-2018", "2017-06-21", "Bill", 10),
        ("2017-2018", "2017-06-21", "Bill Ackerley", 5),
        ("2017-2018", "2017-06-21", "Paul", 3),
        ("2017-2018", "2017-06-21", "Paul Robinson", 2),
        ("2017-2018", "2017-06-21", "Bob", 1),
        ("2017-2018", "2017-06-21", "Jeff", -1),
        ("2017-2018", "2017-06-21", "Scott", -2),
        ("2017-2018", "2017-06-21", "X", -3),
    )
    result = leaderboard_from_labeled(labeled, CURRENT_SEASON, min_games=0)
    members = [p["member"] for p in result["players"]]
    assert members == ["Bill", "Bill Ackerley", "Paul", "Paul Robinson", "Bob", "Jeff", "Scott", "X"]
    assert all(p["player_id"] is None for p in result["players"])


def test_min_games_filter_and_hidden_count():
    labeled = _labeled(
        ("2017-2018", "2017-06-21", "Regular", 5),
        *[("2017-2018", f"2017-07-{day:02d}", "Regular", 5) for day in range(1, 11)],
        ("2017-2018", "2017-06-21", "Guest", 50),
    )
    result = leaderboard_from_labeled(labeled, CURRENT_SEASON)
    assert [p["member"] for p in result["players"]] == ["Regular"]
    assert result["hidden_count"] == 1
    everyone = leaderboard_from_labeled(labeled, CURRENT_SEASON, min_games=0)
    assert [p["member"] for p in everyone["players"]] == ["Regular", "Guest"]
    assert everyone["hidden_count"] == 0


def test_titles_ties_and_the_open_season_is_not_a_title():
    labeled = _labeled(
        ("2025-2026", "2025-08-01", "Steve Sutorius", 10),
        ("2025-2026", "2025-08-02", "Brett Saks", 10),
        ("2025-2026", "2025-08-03", "Allen Avery", 4),
        ("2026-2027", "2026-08-01", "Steve Sutorius", 50),
        ("2026-2027", "2026-08-02", "Brett Saks", 1),
    )
    result = leaderboard_from_labeled(labeled, CURRENT_SEASON, min_games=0)
    by_member = {p["member"]: p for p in result["players"]}
    assert by_member["Steve Sutorius"]["titles"] == ["2025-2026"]
    assert by_member["Brett Saks"]["titles"] == ["2025-2026"]
    assert by_member["Allen Avery"]["titles"] == []


def test_best_season_average_and_seasons_played():
    labeled = _labeled(
        ("2024-2025", "2024-08-01", "Steve Sutorius", 30),
        ("2024-2025", "2024-08-08", "Steve Sutorius", -10),
        ("2025-2026", "2025-08-01", "Steve Sutorius", 40),
        ("2025-2026", "2025-08-08", "Brett Saks", 5),
    )
    result = leaderboard_from_labeled(labeled, CURRENT_SEASON, min_games=0)
    steve = result["players"][0]
    assert steve["best_season"] == {"season": "2025-2026", "quarters": 40}
    assert steve["average_per_game"] == 20
    assert steve["seasons_played"] == 2
    assert result["seasons_covered"] == ["2024-2025", "2025-2026"]


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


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


def test_all_time_endpoint(db):
    """Archive nicknames roll up; the endpoint returns the all-time line per player."""
    steve = _profile(db, "Steve Sutorius")
    _profile(db, "Terry Fuerst")
    _legacy(db, "2017-06-21", "Terry", 10, "historical_sheet")
    _legacy(db, "2020-08-01", "Terry F", 4, "historical_sheet")
    _legacy(db, "2025-08-01", "Steve S", 40, "historical_sheet")
    _legacy(db, "2025-08-01", "Terry Fuerst", 8, "historical_sheet")
    _legacy(db, "2026-07-20", "Steve Sutorius", 5, "primary_sheet")
    db.commit()

    app = FastAPI()
    app.include_router(unified_data.router)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    body = client.get("/data/leaderboard/all-time", params={"min_games": 0}).json()
    by_member = {p["member"]: p for p in body["players"]}
    assert set(by_member) == {"Steve Sutorius", "Terry Fuerst"}
    assert by_member["Steve Sutorius"]["player_id"] == steve.id
    assert (by_member["Steve Sutorius"]["total_quarters"], by_member["Steve Sutorius"]["games_played"]) == (45, 2)
    assert by_member["Steve Sutorius"]["titles"] == ["2025-2026"]
    assert (by_member["Terry Fuerst"]["total_quarters"], by_member["Terry Fuerst"]["games_played"]) == (22, 3)
    assert body["min_games"] == 0
    assert body["hidden_count"] == 0

    default = client.get("/data/leaderboard/all-time").json()
    assert default["min_games"] == 10
    assert default["players"] == []
    assert default["hidden_count"] == 2


def test_archive_all_time_facts():
    """Checked-in archive: Sutorius leads, Terry Fuerst second with 437 games.

    Tolerant bounds: name linking can shift totals by a few quarters.
    """
    rows = json.loads(ARCHIVE_PATH.read_text())
    labeled = []
    for row in rows:
        raw = _round(row["date"], row["member"], row["score"])
        member = ARCHIVE_NAME_ALIASES.get(row["member"].strip().casefold(), row["member"])
        labeled.append((season_name(raw, BOUNDS), _round(row["date"], member, row["score"])))

    result = leaderboard_from_labeled(labeled, CURRENT_SEASON, min_games=0)
    players = result["players"]
    assert players[0]["member"] == "Steve Sutorius"
    assert 7400 <= players[0]["total_quarters"] <= 7800
    terry = players[1]
    assert terry["member"] == "Terry Fuerst"
    assert 6700 <= terry["total_quarters"] <= 7100
    assert 430 <= terry["games_played"] <= 445
    assert terry["seasons_played"] == 9
    # The workbooks' guest subtotal and blank cells are never players.
    assert all(p["member"].strip() and p["member"].strip().casefold() != "pigeons" for p in players)
