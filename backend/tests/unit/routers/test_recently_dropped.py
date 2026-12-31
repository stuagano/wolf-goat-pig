"""Recently dropped players on the weekly signup view."""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import DailySignup, PlayerProfile
from app.routers import signup_admin
from app.routers import signups as signups_module
from app.services.auth_service import get_current_auth0_user, get_current_user

MIGRATION = Path(__file__).resolve().parents[3] / "migrations" / "zz_20261219_daily_signup_cancelled_at_postgres.sql"
WEEK_START = "2026-12-14"
DAY = "2026-12-19"


@pytest.fixture
def env(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'dropped.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(signups_module.database, "SessionLocal", sessions)
    monkeypatch.setattr(signups_module, "get_legacy_signup_service", Mock(return_value=Mock()))
    player = SimpleNamespace(
        id=11,
        name="Stuart",
        legacy_name="Stuart",
        email="stuart@example.com",
    )
    app.dependency_overrides[get_current_user] = lambda: player
    try:
        yield SimpleNamespace(client=TestClient(app), sessions=sessions, engine=engine, player=player)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        engine.dispose()


def _signup_row(**overrides):
    values = {
        "date": DAY,
        "player_profile_id": 11,
        "player_name": "Stuart",
        "signup_time": "2026-12-19T16:00:00",
        "status": "cancelled",
        "created_at": "2026-12-19T16:00:00",
        "updated_at": "2026-12-19T18:00:00",
        "cancelled_at": "2026-12-19T20:12:00",
    }
    values.update(overrides)
    return DailySignup(**values)


def _day(client, date=DAY):
    resp = client.get("/signups/weekly-with-messages", params={"week_start": WEEK_START})
    assert resp.status_code == 200, resp.text
    return next(day for day in resp.json()["daily_summaries"] if day["date"] == date)


def test_cancelling_sets_cancelled_at(env):
    created = env.client.post("/signups", json={"date": DAY})
    assert created.status_code == 200, created.text
    signup_id = created.json()["id"]

    cancelled = env.client.delete(f"/signups/{signup_id}")
    assert cancelled.status_code == 200, cancelled.text

    with env.sessions() as db:
        row = db.get(DailySignup, signup_id)
        assert row.status == "cancelled"
        assert row.cancelled_at
        assert row.cancelled_at == row.updated_at


def test_recently_dropped_is_newest_first(env):
    with env.sessions() as db:
        db.add_all(
            [
                _signup_row(id=1, player_profile_id=1, player_name="Early Drop", cancelled_at="2026-12-19T17:00:00"),
                _signup_row(id=2, player_profile_id=2, player_name="Late Drop", cancelled_at="2026-12-19T20:12:00"),
            ]
        )
        db.commit()

    dropped = _day(env.client)["recently_dropped"]
    assert [row["player_name"] for row in dropped] == ["Late Drop", "Early Drop"]
    assert [row["dropped_at"] for row in dropped] == ["2026-12-19T20:12:00", "2026-12-19T17:00:00"]


def test_resigned_player_is_excluded(env):
    with env.sessions() as db:
        db.add_all(
            [
                _signup_row(id=1, player_profile_id=1, player_name="Came Back", status="cancelled"),
                _signup_row(
                    id=2,
                    player_profile_id=1,
                    player_name="Came Back",
                    status="signed_up",
                    cancelled_at=None,
                    signup_time="2026-12-19T21:00:00",
                ),
            ]
        )
        db.commit()

    assert _day(env.client)["recently_dropped"] == []
    assert [row["player_name"] for row in _day(env.client)["signups"]] == ["Came Back"]


def test_reactivated_player_is_excluded(env, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions() as db:
        db.add(
            PlayerProfile(
                id=1,
                name="Gregg Colburn",
                legacy_name="Gregg Colburn",
                email="gregg@example.com",
                created_at="2025-01-01",
            )
        )
        db.add(_signup_row(id=5, player_profile_id=1, player_name="Gregg Colburn"))
        db.commit()

    def database():
        with sessions() as db:
            yield db

    monkeypatch.setattr(signups_module.database, "SessionLocal", sessions)
    monkeypatch.setattr(signups_module, "_send_signup_confirmation", lambda *args: None)
    monkeypatch.setattr(signups_module, "send_same_day_signup_notifications", lambda *args: None)
    monkeypatch.setattr(signup_admin, "notify_signup_joined", lambda *args: None)
    monkeypatch.setenv("SUPER_ADMIN_EMAILS", "admin@example.com")
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_auth0_user] = lambda: {"sub": "auth0|admin", "email": "admin@example.com"}
    try:
        client = TestClient(app)
        resp = client.patch("/signups/admin/5/signup-time", json={"reactivate": True})
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "signed_up"
        with sessions() as db:
            assert db.get(DailySignup, 5).cancelled_at is None
        assert _day(client)["recently_dropped"] == []
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_auth0_user, None)
        engine.dispose()


def test_null_cancelled_at_falls_back_to_updated_at(env):
    with env.sessions() as db:
        db.add(
            _signup_row(
                id=1,
                player_profile_id=1,
                player_name="Old Drop",
                cancelled_at=None,
                updated_at="2026-12-18T15:30:00",
            )
        )
        db.commit()

    dropped = _day(env.client)["recently_dropped"]
    assert dropped == [{"player_name": "Old Drop", "dropped_at": "2026-12-18T15:30:00"}]


def test_player_who_dropped_twice_appears_once_with_latest_time(env):
    with env.sessions() as db:
        db.add_all(
            [
                _signup_row(id=1, player_profile_id=1, player_name="Twice", cancelled_at="2026-12-19T16:00:00"),
                _signup_row(id=2, player_profile_id=1, player_name="Twice", cancelled_at="2026-12-19T19:45:00"),
            ]
        )
        db.commit()

    dropped = _day(env.client)["recently_dropped"]
    assert dropped == [{"player_name": "Twice", "dropped_at": "2026-12-19T19:45:00"}]


def test_played_status_is_not_treated_as_dropped(env):
    with env.sessions() as db:
        db.add(_signup_row(id=1, player_profile_id=1, player_name="Played", status="played", cancelled_at=None))
        db.commit()

    assert _day(env.client)["recently_dropped"] == []


def test_recently_dropped_response_has_no_emails(env):
    with env.sessions() as db:
        db.add(
            PlayerProfile(
                id=1,
                name="Stuart",
                legacy_name="Stuart",
                email="secret@example.com",
                created_at="2025-01-01",
            )
        )
        db.add(_signup_row(id=1, player_profile_id=1, player_name="Stuart"))
        db.commit()

    dropped = _day(env.client)["recently_dropped"]
    assert dropped
    for row in dropped:
        assert set(row) == {"player_name", "dropped_at"}
        assert "secret@example.com" not in str(row)
        assert "email" not in row


def test_fresh_database_includes_cancelled_at(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    Base.metadata.create_all(engine)
    columns = {column["name"] for column in inspect(engine).get_columns("daily_signups")}
    assert "cancelled_at" in columns
    engine.dispose()


def _postgres_url():
    return (
        os.getenv("SCORE_SAVE_TEST_DATABASE_URL")
        or os.getenv("ROUND_IDENTITY_TEST_DATABASE_URL")
        or "postgresql+psycopg2://stuart@127.0.0.1:5432/postgres"
    )


def test_cancelled_at_migration_is_idempotent():
    engine = create_engine(_postgres_url())
    schema = f"cancelled_at_{uuid4().hex}"
    statements = [
        line.strip()
        for line in MIGRATION.read_text().splitlines()
        if line.strip() and not line.strip().startswith("--")
    ]
    created_schema = False
    try:
        with engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            created_schema = True
            conn.execute(text(f'SET search_path TO "{schema}"'))
            conn.execute(text("CREATE TABLE daily_signups (id INTEGER PRIMARY KEY, status VARCHAR)"))
            for _ in range(2):
                for statement in statements:
                    conn.execute(text(statement.rstrip(";")))
            columns = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = :schema AND table_name = 'daily_signups'"
                    ),
                    {"schema": schema},
                )
            }
        assert "cancelled_at" in columns
    except Exception as exc:
        if "could not connect" in str(exc).lower() or "connection refused" in str(exc).lower():
            pytest.skip(f"PostgreSQL is not available for the migration check: {exc}")
        raise
    finally:
        # Don't mask a skip/connection-refused with a second connect failure.
        if created_schema:
            try:
                with engine.begin() as conn:
                    conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            except Exception:
                pass
        engine.dispose()
