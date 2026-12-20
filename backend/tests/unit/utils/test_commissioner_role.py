"""Commissioner role resolution: grant counts only when active and uniquely linked."""

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import PlayerProfile
from app.services.auth_service import get_current_auth0_user
from app.utils.admin_auth import (
    admin_role,
    is_commissioner_profile,
    require_admin,
    require_commissioner_or_admin,
)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr("app.services.auth_service._send_welcome_email", lambda *args: None)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions() as db:
        db.add_all(
            [
                PlayerProfile(
                    id=1,
                    name="Commissioner",
                    email="commish@example.com",
                    commissioner_granted=1,
                    preferences={"auth0_id": "auth0|commish"},
                    created_at="2026-01-01",
                ),
                PlayerProfile(
                    id=2,
                    name="Plain",
                    email="plain@example.com",
                    preferences={"auth0_id": "auth0|plain"},
                    created_at="2026-01-01",
                ),
                PlayerProfile(
                    id=3,
                    name="Retired",
                    email=None,
                    commissioner_granted=1,
                    is_active=0,
                    preferences={"auth0_id": "auth0|retired"},
                    created_at="2026-01-01",
                ),
                PlayerProfile(
                    id=4,
                    name="Both",
                    email="both@example.com",
                    admin_granted=1,
                    commissioner_granted=1,
                    preferences={"auth0_id": "auth0|both"},
                    created_at="2026-01-01",
                ),
                PlayerProfile(
                    id=5,
                    name="Env Both",
                    email="env@example.com",
                    commissioner_granted=1,
                    preferences={"auth0_id": "auth0|env"},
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
    engine.dispose()


def login(sub, email):
    app.dependency_overrides[get_current_auth0_user] = lambda: {"sub": sub, "email": email}


ADMIN_ONLY = "/players/admin/account-links?query=xx"


def test_commissioner_role_for_flagged_linked_profile(env):
    client, _ = env
    login("auth0|commish", "commish@example.com")
    body = client.get("/players/me").json()
    assert body["role"] == "commissioner"
    assert body["is_commissioner"] is True
    assert body["is_admin"] is False
    assert body["is_super_admin"] is False


def test_admin_outranks_commissioner(env):
    client, _ = env
    login("auth0|both", "both@example.com")
    body = client.get("/players/me").json()
    assert body["role"] == "admin"
    assert body["is_admin"] is True
    assert body["is_commissioner"] is True


def test_super_admin_outranks_commissioner(env):
    client, _ = env
    login("auth0|env", "env@example.com")
    body = client.get("/players/me").json()
    assert body["role"] == "super_admin"
    assert body["is_super_admin"] is True
    assert body["is_admin"] is True
    assert body["is_commissioner"] is True


def test_plain_profile_is_normal(env):
    client, _ = env
    login("auth0|plain", "plain@example.com")
    body = client.get("/players/me").json()
    assert (body["role"], body["is_commissioner"], body["is_admin"]) == ("normal", False, False)


def test_inactive_commissioner_does_not_count(env):
    _, sessions = env
    with sessions() as db:
        user = {"sub": "auth0|retired", "email": "retired@example.com"}
        assert is_commissioner_profile(db, user["sub"]) is False
        assert admin_role(db, user) == "normal"


def test_duplicate_login_does_not_count_as_commissioner(env):
    _, sessions = env
    with sessions() as db:
        db.add(
            PlayerProfile(
                id=6,
                name="Dupe",
                commissioner_granted=1,
                preferences={"auth0_id": "auth0|commish"},
                created_at="2026-01-01",
            )
        )
        db.commit()
        user = {"sub": "auth0|commish", "email": "commish@example.com"}
        assert is_commissioner_profile(db, user["sub"]) is False
        assert admin_role(db, user) == "normal"


def test_commissioner_is_forbidden_on_admin_endpoints(env):
    client, _ = env
    login("auth0|commish", "commish@example.com")
    assert client.get(ADMIN_ONLY).status_code == 403
    assert client.get("/players/admin/admins").status_code == 403
    assert client.get("/players/admin/commissioners").status_code == 403
    assert client.post("/players/admin/commissioners/2").status_code == 403
    assert client.delete("/players/admin/commissioners/1").status_code == 403
    assert client.post("/players/admin/admins/2").status_code == 403


def test_require_commissioner_or_admin_allows_commissioner_and_admin(env):
    _, sessions = env
    with sessions() as db:
        commissioner = {"sub": "auth0|commish", "email": "commish@example.com"}
        admin = {"sub": "auth0|both", "email": "both@example.com"}
        super_admin = {"sub": "auth0|nobody", "email": "env@example.com"}
        plain = {"sub": "auth0|plain", "email": "plain@example.com"}
        assert require_commissioner_or_admin(commissioner, db) == commissioner
        assert require_commissioner_or_admin(admin, db) == admin
        assert require_commissioner_or_admin(super_admin, db) == super_admin
        with pytest.raises(HTTPException) as exc:
            require_commissioner_or_admin(plain, db)
        assert exc.value.status_code == 403


def test_require_admin_still_rejects_commissioner(env):
    _, sessions = env
    with sessions() as db:
        with pytest.raises(HTTPException) as exc:
            require_admin({"sub": "auth0|commish", "email": "commish@example.com"}, db)
        assert exc.value.status_code == 403
        assert exc.value.detail == "Admin access required"


def test_admin_role_values(env):
    _, sessions = env
    with sessions() as db:
        assert admin_role(db, {"sub": "auth0|nobody", "email": "env@example.com"}) == "super_admin"
        assert admin_role(db, {"sub": "auth0|both", "email": "both@example.com"}) == "admin"
        assert admin_role(db, {"sub": "auth0|commish", "email": "commish@example.com"}) == "commissioner"
        assert admin_role(db, {"sub": "auth0|plain", "email": "plain@example.com"}) == "normal"
