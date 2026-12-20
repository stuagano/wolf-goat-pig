"""Commissioner recap commentary API: permissions, length, and lock after send."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import PlayerProfile, WeeklyHighlightSend, WeeklyRecapCommentary
from app.services.auth_service import get_current_auth0_user, get_current_user

WEEK = "2026-10-05"


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions() as db:
        db.add_all(
            [
                PlayerProfile(
                    id=1,
                    name="Pat",
                    email="pat@example.com",
                    commissioner_granted=1,
                    preferences={"auth0_id": "auth0|pat"},
                    created_at="2026-01-01",
                ),
                PlayerProfile(
                    id=2,
                    name="Sam",
                    email="sam@example.com",
                    commissioner_granted=1,
                    preferences={"auth0_id": "auth0|sam"},
                    created_at="2026-01-01",
                ),
                PlayerProfile(
                    id=3,
                    name="Plain",
                    email="plain@example.com",
                    preferences={"auth0_id": "auth0|plain"},
                    created_at="2026-01-01",
                ),
                PlayerProfile(
                    id=4,
                    name="Admin",
                    email="admin@example.com",
                    admin_granted=1,
                    preferences={"auth0_id": "auth0|admin"},
                    created_at="2026-01-01",
                ),
            ]
        )
        db.commit()

    def database():
        with sessions() as db:
            yield db

    monkeypatch.setenv("SUPER_ADMIN_EMAILS", "env@example.com")
    app.dependency_overrides[get_db] = database
    yield TestClient(app), sessions
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_auth0_user, None)
    app.dependency_overrides.pop(get_current_user, None)
    engine.dispose()


def as_user(sessions, *, sub, email, player_id):
    app.dependency_overrides[get_current_auth0_user] = lambda: {"sub": sub, "email": email}
    app.dependency_overrides[get_current_user] = lambda: sessions().get(PlayerProfile, player_id)


def test_plain_player_gets_403(env):
    client, sessions = env
    as_user(sessions, sub="auth0|plain", email="plain@example.com", player_id=3)
    assert client.get(f"/commissioner/recap/{WEEK}").status_code == 403
    assert client.put(f"/commissioner/recap/{WEEK}", json={"text": "Nope"}).status_code == 403


def test_commissioner_and_admin_can_preview_and_save(env):
    client, sessions = env
    as_user(sessions, sub="auth0|pat", email="pat@example.com", player_id=1)
    preview = client.get(f"/commissioner/recap/{WEEK}")
    assert preview.status_code == 200, preview.text
    saved = client.put(f"/commissioner/recap/{WEEK}", json={"text": "Great Sunday."})
    assert saved.status_code == 200, saved.text
    assert saved.json()["text"] == "Great Sunday."

    as_user(sessions, sub="auth0|admin", email="admin@example.com", player_id=4)
    assert client.get(f"/commissioner/recap/{WEEK}").status_code == 200


def test_commissioner_cannot_edit_another_authors_commentary(env):
    client, sessions = env
    as_user(sessions, sub="auth0|sam", email="sam@example.com", player_id=2)
    client.put(f"/commissioner/recap/{WEEK}", json={"text": "Sam's note"})
    as_user(sessions, sub="auth0|pat", email="pat@example.com", player_id=1)
    resp = client.put(f"/commissioner/recap/{WEEK}", json={"text": "Hijack", "author_profile_id": 2})
    assert resp.status_code == 403
    deleted = client.delete(f"/commissioner/recap/{WEEK}", params={"author_profile_id": 2})
    assert deleted.status_code == 403


def test_admin_can_edit_and_clear_another_authors_commentary(env):
    client, sessions = env
    as_user(sessions, sub="auth0|pat", email="pat@example.com", player_id=1)
    client.put(f"/commissioner/recap/{WEEK}", json={"text": "Pat's note"})
    as_user(sessions, sub="auth0|admin", email="admin@example.com", player_id=4)
    edited = client.put(f"/commissioner/recap/{WEEK}", json={"text": "Admin edit", "author_profile_id": 1})
    assert edited.status_code == 200, edited.text
    assert edited.json()["text"] == "Admin edit"
    cleared = client.delete(f"/commissioner/recap/{WEEK}", params={"author_profile_id": 1})
    assert cleared.status_code == 200
    with sessions() as db:
        assert db.query(WeeklyRecapCommentary).count() == 0


def test_length_limit_is_enforced(env):
    client, sessions = env
    as_user(sessions, sub="auth0|pat", email="pat@example.com", player_id=1)
    too_long = client.put(f"/commissioner/recap/{WEEK}", json={"text": "x" * 1001})
    assert too_long.status_code in {400, 422}


def test_edits_lock_after_week_recap_is_sent(env):
    client, sessions = env
    as_user(sessions, sub="auth0|pat", email="pat@example.com", player_id=1)
    client.put(f"/commissioner/recap/{WEEK}", json={"text": "Before send"})
    with sessions() as db:
        db.add(WeeklyHighlightSend(week_start=WEEK, player_profile_id=9, sent_at="2026-10-12T19:00:00"))
        db.commit()
    preview = client.get(f"/commissioner/recap/{WEEK}")
    assert preview.json()["locked"] is True
    save = client.put(f"/commissioner/recap/{WEEK}", json={"text": "Too late"})
    assert save.status_code == 409
    assert "already been sent" in save.json()["detail"]
    clear = client.delete(f"/commissioner/recap/{WEEK}")
    assert clear.status_code == 409
