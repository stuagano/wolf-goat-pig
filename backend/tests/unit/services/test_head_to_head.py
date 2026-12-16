"""Head-to-head and rivals: shared games, records, roll-up, and archive facts."""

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
from app.routers import players, unified_data
from app.services.head_to_head import head_to_head_from_labeled, rivals_from_labeled
from app.services.member_aliases import ARCHIVE_NAME_ALIASES
from app.services.season_card import ARCHIVE_PATH, CURRENT_SEASON, SeasonBounds, season_name

BOUNDS = SeasonBounds(date(2026, 7, 20), None, CURRENT_SEASON)


def _round(day, member, score, *, group="A", location="", player_id=None, source="historical_sheet"):
    return SimpleNamespace(
        date_sortable=day,
        group=group,
        location=location,
        member=member,
        score=score,
        source=source,
        player_id=player_id,
        score_eligible=True,
        game_key=None,
    )


def _labeled(*rows):
    return [(season, _round(day, member, score, **kw)) for season, day, member, score, kw in rows]


def game(day, member, score, *, season="2017-2018", **kw):
    return (season, day, member, score, kw)


def test_shared_game_needs_same_group_and_location():
    """Same day is not one game when the group or the course differs."""
    labeled = _labeled(
        game("2017-06-21", "Bill", 10),
        game("2017-06-21", "Bob", 5),
        game("2017-06-21", "Bill", 10, group="B"),
        game("2017-06-21", "Bob", 1, group="B"),
        game("2017-06-22", "Bill", 2, location="Aldarra"),
        game("2017-06-22", "Bob", 9, location="Aldarra"),
        game("2017-06-22", "Bill", 4, location="Wing Point"),
    )
    result = head_to_head_from_labeled(labeled, "Bill", "Bob", CURRENT_SEASON)
    assert result["record"] == {"wins": 2, "losses": 1, "ties": 0}
    assert result["games_together"] == 3


def test_record_net_and_symmetry():
    labeled = _labeled(
        game("2017-06-21", "Bill", 10),
        game("2017-06-21", "Bob", 5),
        game("2017-06-22", "Bill", -4),
        game("2017-06-22", "Bob", 4),
        game("2017-06-23", "Bill", 6),
        game("2017-06-23", "Bob", 6),
    )
    result = head_to_head_from_labeled(labeled, "Bill", "Bob", CURRENT_SEASON)
    assert result["record"] == {"wins": 1, "losses": 1, "ties": 1}
    assert result["games_together"] == 3
    assert result["net_quarters"] == -3  # (10-5) + (-4-4) + (6-6)
    mirror = head_to_head_from_labeled(labeled, "Bob", "Bill", CURRENT_SEASON)
    assert mirror["record"] == {"wins": 1, "losses": 1, "ties": 1}
    assert mirror["net_quarters"] == 3
    assert mirror["recent_games"][0]["player_a_score"] == result["recent_games"][0]["player_b_score"]


def test_linked_rows_roll_up_to_one_identity():
    """A profile id and its alias-index rows are one player."""
    index = {"terry fuerst": 5}
    labeled = [
        ("2017-2018", _round("2017-06-21", "Terry Fuerst", 10, player_id=5)),
        ("2017-2018", _round("2017-06-21", "Terry Fuerst", 4)),
        ("2017-2018", _round("2017-06-21", "Bob", 6)),
    ]
    result = head_to_head_from_labeled(labeled, "Terry Fuerst", "Bob", CURRENT_SEASON, index=index)
    # Both Terry rows resolve to ("id", 5); one shared game, merged score 14.
    assert result["games_together"] == 1
    assert result["record"] == {"wins": 1, "losses": 0, "ties": 0}
    assert result["player_a"] == {"member": "Terry Fuerst", "player_id": 5}
    rivals = rivals_from_labeled(labeled, "Terry Fuerst", CURRENT_SEASON, min_games=0, index=index)
    assert [r["member"] for r in rivals["rivals"]] == ["Bob"]


def test_pigeons_never_a_player():
    labeled = _labeled(
        game("2017-06-21", "Pigeons", 100),
        game("2017-06-21", "pigeons", 50),
        game("2017-06-21", "Bill", 10),
        game("2017-06-21", "Bob", 5),
    )
    rivals = rivals_from_labeled(labeled, "Bill", CURRENT_SEASON, min_games=0)
    assert [r["member"] for r in rivals["rivals"]] == ["Bob"]
    assert head_to_head_from_labeled(labeled, "Bill", "Pigeons", CURRENT_SEASON) is None


def test_bare_ambiguous_names_stay_separate():
    """Bill and Bill Ackerley share games but are different opponents."""
    labeled = _labeled(
        game("2017-06-21", "Bill", 10),
        game("2017-06-21", "Bill Ackerley", 8),
        game("2017-06-21", "Bob", 5),
    )
    rivals = rivals_from_labeled(labeled, "Bob", CURRENT_SEASON, min_games=0)
    members = {r["member"] for r in rivals["rivals"]}
    assert members == {"Bill", "Bill Ackerley"}
    assert all(r["player_id"] is None for r in rivals["rivals"])


def test_per_season_breakdown_sums_to_overall():
    labeled = _labeled(
        game("2017-06-21", "Bill", 10, season="2017-2018"),
        game("2017-06-21", "Bob", 5, season="2017-2018"),
        game("2018-06-23", "Bill", -2, season="2018-2019"),
        game("2018-06-23", "Bob", 2, season="2018-2019"),
    )
    result = head_to_head_from_labeled(labeled, "Bill", "Bob", CURRENT_SEASON)
    assert [s["season"] for s in result["seasons"]] == ["2017-2018", "2018-2019"]
    assert sum(s["games"] for s in result["seasons"]) == result["games_together"]
    assert sum(s["net_quarters"] for s in result["seasons"]) == result["net_quarters"]
    assert result["seasons"][0]["wins"] == 1 and result["seasons"][1]["losses"] == 1


def test_recent_games_sorted_and_limited():
    labeled = _labeled(
        *[
            entry
            for day in range(1, 8)
            for entry in (
                game(f"2017-06-{day:02d}", "Bill", day),
                game(f"2017-06-{day:02d}", "Bob", 0),
            )
        ]
    )
    result = head_to_head_from_labeled(labeled, "Bill", "Bob", CURRENT_SEASON, limit=3)
    assert len(result["recent_games"]) == 3
    assert [g["date"] for g in result["recent_games"]] == ["2017-06-07", "2017-06-06", "2017-06-05"]
    assert result["recent_games"][0]["winner"] == "a"
    full = head_to_head_from_labeled(labeled, "Bill", "Bob", CURRENT_SEASON, limit=0)
    assert full["recent_games"] == []


def test_rivals_ordering_min_games_and_limit():
    labeled = _labeled(
        game("2017-06-21", "Bill", 1),
        game("2017-06-21", "Bob", 2),
        game("2017-06-21", "Carol", 3),
        game("2017-06-22", "Bill", 1),
        game("2017-06-22", "Bob", 2),
        game("2017-06-23", "Bill", 1),
        game("2017-06-23", "Bob", 2),
    )
    rivals = rivals_from_labeled(labeled, "Bill", CURRENT_SEASON, min_games=0)
    assert [(r["member"], r["games_together"]) for r in rivals["rivals"]] == [("Bob", 3), ("Carol", 1)]
    assert rivals["rivals"][0]["record"] == {"wins": 0, "losses": 3, "ties": 0}
    filtered = rivals_from_labeled(labeled, "Bill", CURRENT_SEASON, min_games=2)
    assert [r["member"] for r in filtered["rivals"]] == ["Bob"]
    capped = rivals_from_labeled(labeled, "Bill", CURRENT_SEASON, min_games=0, limit=1)
    assert [r["member"] for r in capped["rivals"]] == ["Bob"]


def test_unknown_and_self_pairing_return_none():
    labeled = _labeled(game("2017-06-21", "Bill", 1), game("2017-06-21", "Bob", 2))
    assert head_to_head_from_labeled(labeled, "Bill", "Nobody", CURRENT_SEASON) is None
    assert head_to_head_from_labeled(labeled, "Bill", "bill", CURRENT_SEASON) is None
    assert rivals_from_labeled(labeled, "Nobody", CURRENT_SEASON, min_games=0) is None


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


def _legacy(db: Session, day: str, member: str, score: int, source: str, group: str = "A") -> None:
    db.add(
        models.LegacyRound(
            date=day,
            group=group,
            member=member,
            score=score,
            location="Wing Point",
            source=source,
            status="attested",
            synced_at="2026-07-20T00:00:00",
            created_at="2026-07-20T00:00:00",
        )
    )


def _client(db):
    app = FastAPI()
    app.include_router(unified_data.router)
    app.include_router(players.router)
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def test_head_to_head_and_rivals_endpoints(db):
    """Archive nicknames roll up; both endpoints share the same record math."""
    steve = _profile(db, "Steve Sutorius")
    allen = _profile(db, "Allen Avery")
    _legacy(db, "2017-06-21", "Steve S", 10, "historical_sheet")
    _legacy(db, "2017-06-21", "Allen A", 4, "historical_sheet")
    _legacy(db, "2017-06-22", "Steve S", -2, "historical_sheet")
    _legacy(db, "2017-06-22", "Allen A", 2, "historical_sheet")
    _legacy(db, "2026-07-20", "Steve Sutorius", 7, "primary_sheet")
    _legacy(db, "2026-07-20", "Allen Avery", 7, "primary_sheet")
    db.commit()
    client = _client(db)

    body = client.get("/data/rivalries/Steve Sutorius/head-to-head/Allen Avery").json()
    assert body["player_a"] == {"member": "Steve Sutorius", "player_id": steve.id}
    assert body["player_b"] == {"member": "Allen Avery", "player_id": allen.id}
    assert body["record"] == {"wins": 1, "losses": 1, "ties": 1}
    assert body["games_together"] == 3
    assert body["net_quarters"] == 2
    assert len(body["seasons"]) >= 2
    assert body["recent_games"][0]["date"] == "2026-07-20"
    assert body["recent_games"][0]["winner"] == "tie"

    rivals = client.get("/data/rivalries/Allen Avery", params={"min_games": 0}).json()
    assert rivals["player"]["member"] == "Allen Avery"
    assert rivals["rivals"][0]["member"] == "Steve Sutorius"
    assert rivals["rivals"][0]["record"] == {"wins": 1, "losses": 1, "ties": 1}
    assert rivals["rivals"][0]["net_quarters"] == -2

    mirror = client.get("/data/rivalries/Allen Avery/head-to-head/Steve Sutorius").json()
    assert mirror["net_quarters"] == -body["net_quarters"]
    assert mirror["record"]["wins"] == body["record"]["losses"]

    assert client.get("/data/rivalries/Nobody").status_code == 404
    assert client.get("/data/rivalries/Steve Sutorius/head-to-head/Nobody").status_code == 404
    assert client.get("/data/rivalries/Steve Sutorius/head-to-head/Steve Sutorius").status_code == 404


def test_existing_players_stats_head_to_head_unchanged(db):
    """The per-id StatisticsService endpoint keeps its envelope and shape."""
    one = _profile(db, "Steve Sutorius")
    two = _profile(db, "Allen Avery")
    db.commit()
    client = _client(db)

    body = client.get(f"/players/{one.id}/head-to-head/{two.id}").json()
    assert body["success"] is True
    assert body["data"]["player_id"] == one.id
    assert body["data"]["opponent_id"] == two.id
    assert body["data"]["head_to_head"]["status"] == "no_games"
    assert body["data"]["head_to_head"]["games_together"] == 0


def test_archive_head_to_head_facts():
    """Checked-in archive: Sutorius leads Avery about 94-53 over 147 games.

    Tolerant bounds: name linking shifts the Almanac numbers by a game or two.
    """
    rows = json.loads(ARCHIVE_PATH.read_text())
    labeled = []
    for row in rows:
        raw = _round(row["date"], row["member"], row["score"], group=row["group"], location=row["location"])
        member = ARCHIVE_NAME_ALIASES.get(row["member"].strip().casefold(), row["member"])
        shown = _round(row["date"], member, row["score"], group=row["group"], location=row["location"])
        labeled.append((season_name(raw, BOUNDS), shown))

    result = head_to_head_from_labeled(labeled, "Steve Sutorius", "Allen Avery", CURRENT_SEASON)
    assert 90 <= result["record"]["wins"] <= 100
    assert 50 <= result["record"]["losses"] <= 56
    assert result["record"]["ties"] <= 3
    assert 140 <= result["games_together"] <= 155
    record = result["record"]
    assert record["wins"] + record["losses"] + record["ties"] == result["games_together"]
    assert sum(s["games"] for s in result["seasons"]) == result["games_together"]

    mirror = head_to_head_from_labeled(labeled, "Allen Avery", "Steve Sutorius", CURRENT_SEASON)
    assert mirror["record"]["wins"] == record["losses"]
    assert mirror["net_quarters"] == -result["net_quarters"]

    rivals = rivals_from_labeled(labeled, "Steve Sutorius", CURRENT_SEASON, min_games=0)
    members = {r["member"] for r in rivals["rivals"]}
    assert "Allen Avery" in members
    assert all(name.strip().casefold() != "pigeons" for name in members)
    assert rivals["rivals"][0]["member"] == "Allen Avery"
