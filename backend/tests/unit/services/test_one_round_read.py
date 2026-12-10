"""One public profile reads the round list once. Story, leaderboard, and profile alias together."""

from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import get_db
from app.routers import players, round_stories, spreadsheet_sync, unified_data
from app.services import canonical_round_reads
from app.services.unified_data_service import UnifiedDataService, UnifiedRound


def _db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _profile(db, name: str) -> models.PlayerProfile:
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


def _round(db, day: str, member: str, score: int, source: str, group: str = "A") -> None:
    db.add(
        models.LegacyRound(
            date=day,
            group=group,
            member=member,
            score=score,
            location="Wing Point",
            source=source,
            status="attested",
            synced_at="2026-08-01T00:00:00",
            created_at="2026-08-01T00:00:00",
        )
    )


def _client(db) -> TestClient:
    app = FastAPI()
    app.include_router(players.router)
    app.include_router(unified_data.router)
    app.include_router(round_stories.router)
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def _seed(db):
    steve = _profile(db, "Steve Sutorius")
    jeff = _profile(db, "Jeff Green")
    terry = _profile(db, "Terry Fuerst")
    _round(db, "2026-07-20", "Steve Sutorius", 10, "primary_sheet")
    _round(db, "2026-08-04", "Jeff", 6, "database")
    _round(db, "2019-08-30", "Terry", 28, "historical_sheet")
    db.commit()
    return steve, jeff, terry


def test_public_profile_reads_the_round_list_once():
    db = _db()
    _steve, jeff, _terry = _seed(db)
    calls = {"rounds": 0, "alias": 0, "mode": 0}
    real_rounds = UnifiedDataService.get_all_rounds
    real_alias = UnifiedDataService.display_rounds
    real_mode = canonical_round_reads.canonical_mode

    def count_rounds(self, *args, **kwargs):
        calls["rounds"] += 1
        return real_rounds(self, *args, **kwargs)

    def count_alias(self, rounds):
        calls["alias"] += 1
        return real_alias(self, rounds)

    def count_mode(session):
        calls["mode"] += 1
        return real_mode(session)

    client = _client(db)
    with (
        patch.object(UnifiedDataService, "get_all_rounds", count_rounds),
        patch.object(UnifiedDataService, "display_rounds", count_alias),
        patch.object(canonical_round_reads, "canonical_mode", count_mode),
    ):
        body = client.get(f"/players/{jeff.id}/public-profile").json()

    assert calls == {"rounds": 1, "alias": 1, "mode": 1}
    assert body["stats"]["games_played"] == 1
    assert body["stats"]["games_won"] == 1
    assert [row["date"] for row in body["game_history"]] == ["2026-08-04"]


def test_story_leaderboard_and_profile_alias_the_same_way():
    db = _db()
    _steve, jeff, terry = _seed(db)
    client = _client(db)

    profile = client.get(f"/players/{jeff.id}/public-profile").json()
    assert profile["game_history"][0]["date"] == "2026-08-04"
    assert profile["stats"]["games_won"] == 1
    terry_profile = client.get(f"/players/{terry.id}/public-profile").json()
    assert terry_profile["last_played"] == "2019-08-30"

    board = client.get("/data/leaderboard/rounds", params={"scope": "all"}).json()
    names = {player["member"] for game in board for player in game["players"]}
    assert "Jeff Green" in names
    assert "Terry Fuerst" in names
    assert "Jeff" not in names
    assert "Terry" not in names

    jeff_story = client.get("/data/rounds/2026-08-04/A").json()
    terry_story = client.get("/data/rounds/2019-08-30/A").json()
    jeff_players = {player["member"]: player["player_id"] for player in jeff_story["players"]}
    terry_players = {player["member"]: player["player_id"] for player in terry_story["players"]}
    assert jeff_players == {"Jeff Green": jeff.id}
    assert terry_players == {"Terry Fuerst": terry.id}

    listed = client.get("/data/rounds").json()
    listed_names = {row["member"] for row in listed}
    assert "Jeff Green" in listed_names
    assert "Terry Fuerst" in listed_names
    assert "Jeff" not in listed_names

    exported = spreadsheet_sync.get_all_rounds(limit=100, db=db)
    exported_names = {row.member for row in exported}
    assert "Jeff" in exported_names
    assert "Terry" in exported_names
    assert "Jeff Green" not in exported_names
    assert "Terry Fuerst" not in exported_names


def test_canonical_sync_export_keeps_the_recorded_name():
    db = _db()
    db.add(models.AppConfig(name="round_identity", value={"mode": "canonical", "season": 2026, "epoch": 1}))
    db.commit()
    recorded = UnifiedRound("4-Aug", "2026-08-04", "A", "Jeff", 6, "Wing Point", source="database")
    with (
        patch.object(UnifiedDataService, "get_all_rounds", return_value=[recorded]),
        patch.object(UnifiedDataService, "display_rounds", side_effect=AssertionError("sync export must stay raw")),
    ):
        rows = spreadsheet_sync.get_all_rounds(limit=10, db=db)
    assert [row.member for row in rows] == ["Jeff"]
