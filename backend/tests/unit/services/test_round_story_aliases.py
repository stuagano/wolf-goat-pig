"""The round story uses the same archive aliases as the leaderboard."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import get_db
from app.routers import round_stories


def test_archive_round_story_uses_roster_aliases():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    terry = models.PlayerProfile(
        name="Terry Fuerst",
        legacy_name="Terry Fuerst",
        handicap=10,
        is_active=1,
        is_ai=0,
        created_at="2026-01-01T00:00:00",
    )
    jeff = models.PlayerProfile(
        name="Jeff Green",
        legacy_name="Jeff Green",
        handicap=10,
        is_active=1,
        is_ai=0,
        created_at="2026-01-01T00:00:00",
    )
    db.add_all([terry, jeff])
    db.flush()

    def row(day, member, score, source):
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

    row("2019-08-30", "Terry", 10, "historical_sheet")
    row("2019-08-30", "Jeff", 8, "historical_sheet")
    row("2021-05-08", "Jeff G", 6, "historical_sheet")
    row("2026-07-20", "Terry", 7, "primary_sheet")
    db.commit()

    app = FastAPI()
    app.include_router(round_stories.router)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    august = client.get("/data/rounds/2019-08-30/A", params={"location": "Wing Point"})
    assert august.status_code == 200
    august_players = {player["member"]: player for player in august.json()["players"]}
    assert august_players["Terry Fuerst"]["player_id"] == terry.id
    assert august_players["Jeff"]["player_id"] is None

    may = client.get("/data/rounds/2021-05-08/A", params={"location": "Wing Point"})
    assert may.status_code == 200
    may_players = {player["member"]: player for player in may.json()["players"]}
    assert may_players["Jeff Green"]["player_id"] == jeff.id

    sheet = client.get("/data/rounds/2026-07-20/A", params={"location": "Wing Point"})
    assert sheet.status_code == 200
    assert sheet.json()["players"] == [{"member": "Terry", "quarters": 7.0, "player_id": None}]
    db.close()
