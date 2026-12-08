"""Profile, standings, rounds, and stored-stat reads share every scored round."""

from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import get_db
from app.routers import leaderboard, players, unified_data
from app.services.unified_data_service import UnifiedDataService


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


def _sheet(db: Session, day: str, member: str, score: int) -> None:
    db.add(
        models.LegacyRound(
            date=day,
            group="A",
            member=member,
            score=score,
            location="Wing Point",
            source="primary_sheet",
            status="attested",
            synced_at="2026-07-20T00:00:00",
            created_at="2026-07-20T00:00:00",
        )
    )


def _app_game(db: Session, game_id: str, played: str, scores: list[tuple[str, float, int | None]]) -> None:
    record = models.GameRecord(
        game_id=game_id,
        course_name="Wing Point Golf & Country Club",
        completed_at=played,
        created_at=played,
        player_count=len(scores),
    )
    db.add(record)
    db.flush()
    for name, quarters, profile_id in scores:
        db.add(
            models.GamePlayerResult(
                game_record_id=record.id,
                player_profile_id=profile_id,
                player_name=name,
                total_earnings=quarters,
                created_at=played,
            )
        )


@pytest.fixture
def history(db):
    """The live disagreement: pre-sheet app rounds, an Apr 9 bare-name game, a stale stats row."""
    allen = _profile(db, "Allen Avery")
    jeff = _profile(db, "Jeff Green")
    gregg = _profile(db, "Gregg Colburn")
    stuart = _profile(db, "Stuart Gano")
    _sheet(db, "2026-07-20", "Allen Avery", -45)
    _sheet(db, "2026-07-20", "Stuart", -4)  # sheet text stays sheet text
    _app_game(db, "june", "2026-06-26T15:00:00", [("Allen Avery", 29, allen.id)])
    _app_game(
        db,
        "apr9",
        "2026-04-09T15:00:00",
        [("Alan", 156, None), ("Stuart", -4, None), ("Jeff", -132, None), ("Gregg", -20, None)],
    )
    db.add(
        models.PlayerStatistics(
            player_id=allen.id,
            games_played=91,
            games_won=0,
            total_earnings=-1744,
            favorite_game_mode="wolf_goat_pig",
            preferred_player_count=4,
            last_updated="2026-05-09T17:22:29",
        )
    )
    db.commit()
    return {"allen": allen, "jeff": jeff, "gregg": gregg, "stuart": stuart}


def _client(db: Session) -> TestClient:
    app = FastAPI()
    app.include_router(players.router)
    app.include_router(leaderboard.router)
    app.include_router(unified_data.router)
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def test_every_stats_view_counts_all_scored_rounds_including_bare_names(db, history):
    allen = history["allen"]
    client = _client(db)

    standings = {row["member"]: row for row in client.get("/data/leaderboard").json()}
    assert "Alan" not in standings
    assert "Jeff" not in standings
    assert "Gregg" not in standings
    # The sheet row is still the sheet's own "Stuart". The app's Stuart rolls into Stuart Gano.
    assert standings["Stuart"]["rounds"] == 1
    assert standings["Stuart"]["quarters"] == -4
    assert (standings["Allen Avery"]["rounds"], standings["Allen Avery"]["quarters"]) == (3, 140)
    assert standings["Allen Avery"]["player_id"] == allen.id
    assert (standings["Jeff Green"]["rounds"], standings["Jeff Green"]["quarters"]) == (1, -132)
    assert (standings["Gregg Colburn"]["rounds"], standings["Gregg Colburn"]["quarters"]) == (1, -20)
    assert (standings["Stuart Gano"]["rounds"], standings["Stuart Gano"]["quarters"]) == (1, -4)

    profile = client.get(f"/players/{allen.id}/public-profile", params={"history_limit": 0}).json()
    summary = profile["history_summary"]
    assert (summary["scored_rounds"], summary["total_quarters"]) == (3, 140)
    assert (profile["stats"]["games_played"], profile["stats"]["total_earnings"]) == (3, 140)

    statistics = client.get(f"/players/{allen.id}/statistics").json()
    assert (statistics["games_played"], statistics["total_earnings"], statistics["scored_round_count"]) == (3, 140, 3)
    # The stored row is what feeds other detail fields, and the read does not rewrite it.
    stored = db.get(models.PlayerStatistics, statistics["id"])
    assert (stored.games_played, stored.total_earnings) == (91, -1744)

    enhanced = {row["player_name"]: row for row in client.get("/leaderboard/ghin-enhanced").json()}
    assert (enhanced["Allen Avery"]["games_played"], enhanced["Allen Avery"]["total_earnings"]) == (3, 140)
    assert (enhanced["Jeff Green"]["games_played"], enhanced["Jeff Green"]["total_earnings"]) == (1, -132)

    rounds = client.get("/data/leaderboard/rounds").json()
    april = next(game for game in rounds if game["date_sortable"] == "2026-04-09")
    assert {player["member"] for player in april["players"]} == {
        "Allen Avery",
        "Stuart Gano",
        "Jeff Green",
        "Gregg Colburn",
    }
    allen_scores = [
        player["quarters"]
        for game in rounds
        for player in game["players"]
        if player["member"] == "Allen Avery" and player["quarters"] is not None
    ]
    assert (len(allen_scores), sum(allen_scores)) == (3, 140)

    season = client.get("/data/leaderboard/rounds", params={"scope": "season"}).json()
    assert all(game["date_sortable"] >= "2026-07-20" for game in season)
    assert all(game["date_sortable"] != "2026-04-09" for game in season)

    best = client.get("/data/leaderboard/scores", params={"kind": "best", "limit": 10}).json()
    assert best[0]["member"] == "Allen Avery"
    assert best[0]["quarters"] == 156
    season_best = client.get("/data/leaderboard/scores", params={"kind": "best", "limit": 10, "scope": "season"}).json()
    assert [row["quarters"] for row in season_best] == [-4, -45]


def test_sheet_sync_read_keeps_sheet_names(db, history):
    """The cache refresh reads sheet rows only and must persist the sheet's text."""
    rounds = UnifiedDataService(db).get_all_rounds(include_database=False)
    assert {row.member for row in rounds} == {"Allen Avery", "Stuart"}


def test_alias_stops_when_the_bare_name_or_the_target_is_ambiguous(db):
    _profile(db, "Jeff")
    _profile(db, "Jeff Green")
    other = _profile(db, "Other Jeff")
    other.legacy_name = "Jeff Green"
    _profile(db, "Allen Avery")
    blocked = _profile(db, "Not Allen")
    _app_game(db, "bare-jeff", "2026-04-09T15:00:00", [("Jeff", 10, None)])
    _app_game(db, "linked-elsewhere", "2026-04-10T15:00:00", [("Alan", 5, blocked.id)])
    db.commit()

    standings = {row.member: row for row in UnifiedDataService(db).get_unified_leaderboard()}
    # "Jeff" is its own profile, and two profiles claim "Jeff Green".
    assert standings["Jeff"].rounds == 1
    assert "Jeff Green" not in standings
    # Alan would be Allen Avery, except this row is already tied to someone else.
    assert standings["Alan"].rounds == 1
    assert "Allen Avery" not in standings
    stored = {row.member for row in UnifiedDataService(db).get_all_rounds() if row.source == "database"}
    assert "Alan" in stored
    assert "Jeff" in stored


def test_alias_mapping_is_idempotent(db, history):
    service = UnifiedDataService(db)
    once = [(row.member, row.player_id, row.score) for row in service.display_rounds(service.get_all_rounds())]
    twice = [
        (row.member, row.player_id, row.score)
        for row in service.display_rounds(service.display_rounds(service.get_all_rounds()))
    ]
    assert once == twice
    assert ("Alan",) not in {(member,) for member, _, _ in twice}
