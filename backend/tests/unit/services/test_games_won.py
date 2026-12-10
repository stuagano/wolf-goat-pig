"""A win is the most quarters in the foursome. Ties each count. Stored wins do not."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import get_db
from app.routers import players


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


def _round(db, day: str, member: str, score: int, source: str, group: str = "A", location: str = "Wing Point") -> None:
    db.add(
        models.LegacyRound(
            date=day,
            group=group,
            member=member,
            score=score,
            location=location,
            source=source,
            status="attested",
            synced_at="2026-08-01T00:00:00",
            created_at="2026-08-01T00:00:00",
        )
    )


def test_games_won_follow_the_rounds_and_solo_wins_are_omitted():
    db = _db()
    steve = _profile(db, "Steve Sutorius")
    brett = _profile(db, "Brett Saks")
    jeff = _profile(db, "Jeff Green")
    db.add(
        models.PlayerStatistics(
            player_id=steve.id,
            games_played=37,
            games_won=36,
            solo_wins=11,
            total_earnings=999,
            last_updated="2026-08-01T00:00:00",
        )
    )
    # Steve leads, they tie, Brett leads one course, Steve leads the other course
    # the same day, and a recorded "Jeff" is Jeff Green.
    for day, member, score, source, location in (
        ("2026-08-01", "Steve Sutorius", 10, "primary_sheet", "Wing Point"),
        ("2026-08-01", "Brett Saks", 4, "primary_sheet", "Wing Point"),
        ("2026-08-02", "Steve Sutorius", 8, "primary_sheet", "Wing Point"),
        ("2026-08-02", "Brett Saks", 8, "primary_sheet", "Wing Point"),
        ("2026-08-04", "Steve Sutorius", 2, "database", "Wing Point"),
        ("2026-08-04", "Jeff", 6, "database", "Wing Point"),
        ("2026-08-05", "Steve Sutorius", 3, "primary_sheet", "Wing Point"),
        ("2026-08-05", "Brett Saks", 5, "primary_sheet", "Wing Point"),
        ("2026-08-05", "Steve Sutorius", 4, "primary_sheet", "Gold Mountain"),
        ("2026-08-05", "Brett Saks", 1, "primary_sheet", "Gold Mountain"),
    ):
        _round(db, day, member, score, source, location=location)
    db.commit()

    app = FastAPI()
    app.include_router(players.router)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    steve_stats = client.get(f"/players/{steve.id}/public-profile").json()["stats"]
    brett_stats = client.get(f"/players/{brett.id}/public-profile").json()["stats"]
    jeff_stats = client.get(f"/players/{jeff.id}/public-profile").json()["stats"]

    assert steve_stats["games_played"] == 5
    assert steve_stats["games_won"] == 3
    assert steve_stats["total_earnings"] == 27
    assert brett_stats["games_played"] == 4
    assert brett_stats["games_won"] == 2
    assert jeff_stats["games_played"] == 1
    assert jeff_stats["games_won"] == 1
    assert "solo_wins" not in steve_stats
    stored = db.query(models.PlayerStatistics).filter_by(player_id=steve.id).one()
    assert stored.games_won == 36
    assert stored.solo_wins == 11
