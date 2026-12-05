"""Admins add a linked player to an upcoming day's sign-up sheet."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import DailySignup, PlayerProfile
from app.routers import signup_admin, signups
from app.services.auth_service import get_current_auth0_user
from app.utils.time import club_today, utc_now

ADMIN = {"sub": "auth0|admin", "email": "admin@example.com"}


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
                    name="Gregg Colburn",
                    legacy_name="Gregg Colburn",
                    email="gregg@example.com",
                    created_at="2025-01-01",
                ),
                PlayerProfile(id=2, name="Unlinked Person", email="u@example.com", created_at="2025-01-01"),
                PlayerProfile(id=3, name="Retired", legacy_name="Old Name", is_active=0, created_at="2025-01-01"),
                PlayerProfile(id=4, name="Chip Halbert", legacy_name="Chip Halbert", created_at="2025-01-01"),
            ]
        )
        db.commit()

    def database():
        with sessions() as db:
            yield db

    sent = []
    alerted = []
    monkeypatch.setattr(signups, "_send_signup_confirmation", lambda *args: sent.append(args))
    monkeypatch.setattr(signups, "send_same_day_signup_notifications", lambda *args: alerted.append(args))
    monkeypatch.setenv("SUPER_ADMIN_EMAILS", "admin@example.com")
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_auth0_user] = lambda: ADMIN
    yield TestClient(app), sessions, sent
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_auth0_user, None)
    engine.dispose()


def upcoming(days=3):
    return (club_today() + timedelta(days=days)).isoformat()


def test_players_list_includes_unlinked_profiles_by_display_name(env):
    client, _, _ = env
    body = client.get("/signups/admin/players").json()
    assert body["players"] == [
        {"id": 4, "name": "Chip Halbert", "legacy_name": "Chip Halbert"},
        {"id": 1, "name": "Gregg Colburn", "legacy_name": "Gregg Colburn"},
        {"id": 2, "name": "Unlinked Person", "legacy_name": None},
    ]


def test_admin_adds_a_player_as_if_they_signed_up(env):
    client, sessions, sent = env
    day = upcoming()
    resp = client.post("/signups/admin", json={"date": day, "player_profile_id": 1, "notes": "Texted Jeff"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["player_profile_id"], body["player_name"], body["date"], body["status"]) == (
        1,
        "Gregg Colburn",
        day,
        "signed_up",
    )
    assert body["notes"] == "Texted Jeff"
    assert sent == [(body["id"], "gregg@example.com", "Gregg Colburn", day)]
    with sessions() as db:
        assert db.query(DailySignup).filter_by(date=day, player_profile_id=1).count() == 1


def test_today_is_allowed(env):
    client, _, _ = env
    assert client.post("/signups/admin", json={"date": upcoming(0), "player_profile_id": 4}).status_code == 200


def test_duplicate_is_400(env):
    client, _, _ = env
    day = upcoming()
    client.post("/signups/admin", json={"date": day, "player_profile_id": 1})
    resp = client.post("/signups/admin", json={"date": day, "player_profile_id": 1})
    assert resp.status_code == 400
    assert "already signed up" in resp.json()["detail"]


def test_past_date_is_400(env):
    client, _, _ = env
    resp = client.post("/signups/admin", json={"date": upcoming(-1), "player_profile_id": 1})
    assert resp.status_code == 400
    assert "today or a future date" in resp.json()["detail"]


def test_admin_adds_unlinked_player_under_profile_name(env):
    client, sessions, sent = env
    day = upcoming()
    resp = client.post("/signups/admin", json={"date": day, "player_profile_id": 2})
    assert resp.status_code == 200, resp.text
    assert resp.json()["player_name"] == "Unlinked Person"
    assert sent == [(resp.json()["id"], "u@example.com", "Unlinked Person", day)]
    with sessions() as db:
        assert db.query(DailySignup).filter_by(date=day, player_profile_id=2).count() == 1


@pytest.mark.parametrize("pid", [3, 999])
def test_inactive_or_missing_profile_is_400(env, pid):
    client, sessions, _ = env
    resp = client.post("/signups/admin", json={"date": upcoming(), "player_profile_id": pid})
    assert resp.status_code == 400
    with sessions() as db:
        assert db.query(DailySignup).count() == 0


def test_non_admin_is_403(env):
    client, _, _ = env
    app.dependency_overrides[get_current_auth0_user] = lambda: {"sub": "auth0|x", "email": "player@example.com"}
    assert client.get("/signups/admin/players").status_code == 403
    assert client.post("/signups/admin", json={"date": upcoming(), "player_profile_id": 1}).status_code == 403
    assert client.patch("/signups/admin/1/signup-time", json={"signup_time": "2026-11-30T19:20:00"}).status_code == 403


def _order(sessions, day):
    with sessions() as db:
        rows = (
            db.query(DailySignup)
            .filter(DailySignup.date == day, DailySignup.status != "cancelled")
            .order_by(DailySignup.signup_time, DailySignup.id)
            .all()
        )
        return [(row.player_profile_id, row.signup_time) for row in rows]


def test_omitted_signup_time_still_stamps_now(env):
    client, _, _ = env
    before = utc_now()
    resp = client.post("/signups/admin", json={"date": upcoming(), "player_profile_id": 4})
    after = utc_now()
    assert resp.status_code == 200, resp.text
    body = resp.json()
    stamped = datetime.fromisoformat(body["signup_time"])
    assert before <= stamped <= after
    assert body["created_at"] == body["signup_time"]
    assert body["updated_at"] == body["signup_time"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-11-30T19:20:00", "2026-11-30T19:20:00.000000"),
        ("2026-11-30T19:20:00Z", "2026-11-30T19:20:00.000000"),
        ("2026-11-30T19:20:00.000Z", "2026-11-30T19:20:00.000000"),
        ("2026-11-30T11:20:00-08:00", "2026-11-30T19:20:00.000000"),
        ("2026-11-30T19:20:00.500000+00:00", "2026-11-30T19:20:00.500000"),
    ],
)
def test_admin_add_stores_supplied_signup_time_as_utc(env, raw, expected):
    client, sessions, _ = env
    day = upcoming()
    client.post("/signups/admin", json={"date": day, "player_profile_id": 4})
    resp = client.post(
        "/signups/admin",
        json={"date": day, "player_profile_id": 1, "signup_time": raw},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["signup_time"] == expected
    assert body["created_at"] == expected
    assert _order(sessions, day)[0] == (1, expected)


@pytest.mark.parametrize("raw", ["2099-01-01T00:00:00", "2099-01-01T00:00:00Z", "not-a-time", "2026-11-30"])
def test_admin_add_rejects_future_or_unusable_signup_time(env, raw):
    client, sessions, _ = env
    resp = client.post(
        "/signups/admin",
        json={"date": upcoming(), "player_profile_id": 1, "signup_time": raw},
    )
    assert resp.status_code == 422
    with sessions() as db:
        assert db.query(DailySignup).count() == 0


def test_admin_add_rejects_absurdly_old_signup_time(env):
    client, sessions, _ = env
    resp = client.post(
        "/signups/admin",
        json={"date": upcoming(), "player_profile_id": 1, "signup_time": "1970-01-01T00:00:00"},
    )
    assert resp.status_code == 422
    assert "past" in resp.text.lower()
    with sessions() as db:
        assert db.query(DailySignup).count() == 0


def test_admin_can_move_an_existing_signup_earlier(env):
    client, sessions, _ = env
    day = upcoming()
    client.post("/signups/admin", json={"date": day, "player_profile_id": 4})
    added = client.post("/signups/admin", json={"date": day, "player_profile_id": 1})
    signup_id = added.json()["id"]
    restored = "2026-11-30T19:20:00Z"
    resp = client.patch(f"/signups/admin/{signup_id}/signup-time", json={"signup_time": restored})
    assert resp.status_code == 200, resp.text
    assert resp.json()["signup_time"] == "2026-11-30T19:20:00.000000"
    assert resp.json()["created_at"] == added.json()["created_at"]
    assert _order(sessions, day)[0][0] == 1


def test_admin_reactivates_cancelled_signup_and_keeps_its_time(env):
    client, sessions, sent = env
    day = upcoming()
    added = client.post(
        "/signups/admin",
        json={"date": day, "player_profile_id": 1, "signup_time": "2026-11-30T19:20:00"},
    )
    signup_id = added.json()["id"]
    original = added.json()["signup_time"]
    with sessions() as db:
        row = db.get(DailySignup, signup_id)
        row.status = "cancelled"
        db.commit()
    sent.clear()

    resp = client.patch(f"/signups/admin/{signup_id}/signup-time", json={"reactivate": True})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "signed_up"
    assert body["signup_time"] == original
    assert sent == [(signup_id, "gregg@example.com", "Gregg Colburn", day)]
    assert _order(sessions, day) == [(1, original)]


def test_reactivate_can_also_set_a_new_time(env):
    client, sessions, _ = env
    day = upcoming()
    added = client.post("/signups/admin", json={"date": day, "player_profile_id": 1})
    signup_id = added.json()["id"]
    with sessions() as db:
        row = db.get(DailySignup, signup_id)
        row.status = "cancelled"
        db.commit()

    resp = client.patch(
        f"/signups/admin/{signup_id}/signup-time",
        json={"reactivate": True, "signup_time": "2026-11-30T19:20:00"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "signed_up"
    assert resp.json()["signup_time"] == "2026-11-30T19:20:00.000000"


def test_patch_time_on_cancelled_signup_does_not_reactivate(env):
    client, sessions, sent = env
    added = client.post("/signups/admin", json={"date": upcoming(), "player_profile_id": 1})
    signup_id = added.json()["id"]
    with sessions() as db:
        row = db.get(DailySignup, signup_id)
        row.status = "cancelled"
        db.commit()
    sent.clear()

    resp = client.patch(
        f"/signups/admin/{signup_id}/signup-time",
        json={"signup_time": "2026-11-30T19:20:00"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"
    assert resp.json()["signup_time"] == "2026-11-30T19:20:00.000000"
    assert sent == []


def test_reactivate_rejects_a_second_active_signup(env):
    client, sessions, _ = env
    day = upcoming()
    cancelled = client.post(
        "/signups/admin",
        json={"date": day, "player_profile_id": 1, "signup_time": "2026-11-30T19:20:00"},
    )
    with sessions() as db:
        row = db.get(DailySignup, cancelled.json()["id"])
        row.status = "cancelled"
        db.commit()
    client.post("/signups/admin", json={"date": day, "player_profile_id": 1})

    resp = client.patch(
        f"/signups/admin/{cancelled.json()['id']}/signup-time",
        json={"reactivate": True},
    )
    assert resp.status_code == 400
    assert "already signed up" in resp.json()["detail"]


def test_patch_signup_time_missing_is_404(env):
    client, _, _ = env
    resp = client.patch("/signups/admin/999/signup-time", json={"signup_time": "2026-11-30T19:20:00"})
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Sign-up not found"


def test_patch_signup_time_requires_a_change(env):
    client, _, _ = env
    added = client.post("/signups/admin", json={"date": upcoming(), "player_profile_id": 1})
    resp = client.patch(f"/signups/admin/{added.json()['id']}/signup-time", json={})
    assert resp.status_code == 422


def test_patch_signup_time_rejects_future_and_absurd(env):
    client, sessions, _ = env
    added = client.post("/signups/admin", json={"date": upcoming(), "player_profile_id": 1})
    signup_id = added.json()["id"]
    future = client.patch(f"/signups/admin/{signup_id}/signup-time", json={"signup_time": "2099-06-01T12:00:00"})
    ancient = client.patch(f"/signups/admin/{signup_id}/signup-time", json={"signup_time": "1970-01-01T00:00:00Z"})
    assert future.status_code == 422
    assert ancient.status_code == 422
    with sessions() as db:
        assert db.get(DailySignup, signup_id).signup_time == added.json()["signup_time"]
