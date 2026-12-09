"""Unit tests for players router — CRUD, validation, error handling."""

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import get_db
from app.main import app
from app.models import Base, PlayerProfile
from app.services import legacy_player_service as legacy_svc
from app.services.auth_service import get_current_auth0_user, get_current_user
from app.utils.admin_auth import require_admin

client = TestClient(app)


def post_player_as_admin(payload):
    """POST /players is admin-only; create fixtures through an admin override."""
    previous = app.dependency_overrides.get(require_admin)
    app.dependency_overrides[require_admin] = lambda: {"sub": "auth0|admin"}
    try:
        return client.post("/players", json=payload)
    finally:
        if previous is None:
            app.dependency_overrides.pop(require_admin, None)
        else:
            app.dependency_overrides[require_admin] = previous


_me_engine = create_engine("sqlite:///./test_players_me.db", connect_args={"check_same_thread": False})
_MeSession = sessionmaker(autocommit=False, autoflush=False, bind=_me_engine)


def _make_user(**kwargs) -> PlayerProfile:
    """A minimally-valid (unsaved) profile for GET /players/me overrides."""
    defaults = {
        "id": 1,
        "name": "Test Golfer",
        "email": "golfer@example.com",
        "legacy_name": "Test Golfer",
        "handicap": 18.0,
        "handicap_source": "default",
        "is_active": 1,
        "is_ai": 0,
        "created_at": "2026-01-01T00:00:00",
    }
    defaults.update(kwargs)
    return PlayerProfile(**defaults)


class TestMyProfileComputedFields:
    """GET /players/me adds computed is_admin (#316) and legacy_name_suggestion (#322)."""

    def setup_method(self):
        Base.metadata.create_all(bind=_me_engine)

        def _get_db():
            session = _MeSession()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = _get_db
        app.dependency_overrides[get_current_auth0_user] = lambda: {
            "sub": "auth0|test",
            "email": "golfer@example.com",
            "name": "Test Golfer",
        }

    def teardown_method(self):
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_current_auth0_user, None)
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=_me_engine)

    def test_is_admin_true_for_allowlisted_email(self, monkeypatch):
        monkeypatch.setenv("SUPER_ADMIN_EMAILS", "Boss@Example.com")
        app.dependency_overrides[get_current_user] = lambda: _make_user(email="boss@example.com")
        app.dependency_overrides[get_current_auth0_user] = lambda: {
            "sub": "auth0|boss",
            "email": "boss@example.com",
            "name": "Boss",
        }
        resp = client.get("/players/me")
        assert resp.status_code == 200
        assert resp.json()["is_admin"] is True
        assert resp.json()["is_super_admin"] is True
        assert resp.json()["role"] == "super_admin"

    def test_is_admin_false_for_non_allowlisted_email(self, monkeypatch):
        monkeypatch.setenv("ADMIN_EMAILS", "boss@example.com")
        app.dependency_overrides[get_current_user] = lambda: _make_user(email="nobody@example.com")
        resp = client.get("/players/me")
        assert resp.status_code == 200
        assert resp.json()["is_admin"] is False
        assert resp.json()["is_super_admin"] is False
        assert resp.json()["role"] == "normal"

    def test_fuzzy_suggestion_surfaced_when_unlinked(self):
        seed = _MeSession()
        try:
            legacy_svc.add_legacy_player("Jonathan Smith", db=seed)
        finally:
            seed.close()

        app.dependency_overrides[get_current_user] = lambda: _make_user(
            name="Jonathon Smith", legacy_name=None, email="jon@example.com"
        )
        resp = client.get("/players/me")
        data = resp.json()
        assert data["legacy_name"] is None
        # A fuzzy match is surfaced as a suggestion, never auto-linked.
        assert data["legacy_name_suggestion"] == "Jonathan Smith"

    def test_claimed_name_is_not_surfaced_as_one_click_suggestion(self):
        seed = _MeSession()
        try:
            legacy_svc.add_legacy_player("Shared Name", db=seed)
            seed.add(
                _make_user(
                    id=1,
                    name="Owner Account",
                    email="owner@example.com",
                    legacy_name="Shared Name",
                )
            )
            seed.commit()
        finally:
            seed.close()

        app.dependency_overrides[get_current_user] = lambda: _make_user(
            id=2,
            name="Shared Name",
            email="claimant@example.com",
            legacy_name=None,
        )
        resp = client.get("/players/me")

        assert resp.status_code == 200
        assert resp.json()["legacy_name_suggestion"] is None

    def test_next_available_name_is_suggested_when_closest_match_is_claimed(self):
        seed = _MeSession()
        try:
            legacy_svc.add_legacy_player("Jon Smith", db=seed)
            legacy_svc.add_legacy_player("John Smith", db=seed)
            seed.add(
                _make_user(
                    id=1,
                    name="Owner Account",
                    email="owner@example.com",
                    legacy_name="Jon Smith",
                )
            )
            seed.commit()
        finally:
            seed.close()

        app.dependency_overrides[get_current_user] = lambda: _make_user(
            id=2,
            name="Jon Smith",
            email="claimant@example.com",
            legacy_name=None,
        )
        resp = client.get("/players/me")

        assert resp.status_code == 200
        assert resp.json()["legacy_name_suggestion"] == "John Smith"

    def test_linking_name_claimed_by_another_profile_returns_conflict(self):
        seed = _MeSession()
        try:
            legacy_svc.add_legacy_player("Shared Name", db=seed)
            owner = _make_user(
                id=1,
                name="Owner Account",
                email="owner@example.com",
                legacy_name="Shared Name",
                preferences={"auth0_id": "auth0|owner"},
            )
            claimant = _make_user(
                id=2,
                name="Claimant Account",
                email="claimant@example.com",
                legacy_name=None,
            )
            seed.add_all([owner, claimant])
            seed.commit()
        finally:
            seed.close()

        app.dependency_overrides[get_current_user] = lambda: _make_user(
            id=2,
            name="Claimant Account",
            email="claimant@example.com",
            legacy_name=None,
        )
        resp = client.put(
            "/players/me/legacy-name",
            json={"legacy_name": "Shared Name"},
        )

        assert resp.status_code == 409
        assert "Ask a club admin" in resp.json()["detail"]

        verify = _MeSession()
        try:
            unchanged_claimant = verify.get(PlayerProfile, 2)
            assert unchanged_claimant is not None
            assert unchanged_claimant.legacy_name is None
        finally:
            verify.close()


def unique_name(prefix="Player"):
    """Generate a unique player name to avoid duplicate conflicts."""
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def unique_email(prefix="player"):
    return f"{prefix}-{uuid.uuid4().hex[:8]}@test.com"


# ── GET /players ──────────────────────────────────────────────────────────────


class TestGetPlayers:
    def test_list_players_returns_200(self):
        resp = client.get("/players")
        assert resp.status_code == 200

    def test_list_players_returns_list(self):
        resp = client.get("/players")
        assert isinstance(resp.json(), list)

    def test_all_players_returns_200(self):
        resp = client.get("/players/all")
        assert resp.status_code == 200

    def test_all_players_returns_list(self):
        resp = client.get("/players/all")
        assert isinstance(resp.json(), list)

    def test_public_player_reads_never_expose_email(self):
        name = unique_name("Private")
        created = post_player_as_admin({"name": name, "email": unique_email()})
        assert created.status_code in (200, 201)

        lists = [client.get("/players").json(), client.get("/players/all").json()]
        by_name = client.get(f"/players/name/{name}").json()
        assert by_name["name"] == name
        for player in [by_name, *(p for players in lists for p in players)]:
            assert "email" not in player

    def test_public_reads_hide_payment_auth_and_ghin(self):
        """Anonymous visitors can see a roster card, not Venmo, GHIN, or Auth0."""
        from app import database

        name = unique_name("Leak")
        email = unique_email("leak")
        ghin_id = f"9{uuid.uuid4().int % 10**7:07d}"
        created = post_player_as_admin({"name": name, "email": email, "handicap": 8.0})
        assert created.status_code in (200, 201)
        player_id = created.json()["id"]
        db = database.SessionLocal()
        try:
            db.query(PlayerProfile).filter(PlayerProfile.id == player_id).update(
                {
                    "venmo_handle": "@secret-venmo",
                    "ghin_id": ghin_id,
                    "legacy_name": email,
                    "preferences": {"auth0_id": "auth0|secret-subject", "display_hints": True},
                }
            )
            db.commit()
        finally:
            db.close()

        secret_keys = ("email", "venmo_handle", "ghin_id", "preferences")
        for path in ("/players", "/players/all", f"/players/name/{name}"):
            resp = client.get(path)
            assert resp.status_code == 200, resp.text
            payload = resp.json()
            player = payload if isinstance(payload, dict) else next(p for p in payload if p["id"] == player_id)
            assert player["name"] == name
            assert player["id"] == player_id
            assert player["legacy_name"] is None
            for key in secret_keys:
                assert key not in player
            dumped = json.dumps(player)
            assert "auth0|secret-subject" not in dumped
            assert "@secret-venmo" not in dumped
            assert email not in dumped
            assert ghin_id not in dumped

        public = client.get(f"/players/{player_id}/public-profile")
        assert public.status_code == 200
        assert "venmo_handle" not in public.json()
        assert "@secret-venmo" not in public.text
        assert "auth0|secret-subject" not in public.text

        with_stats = client.get(f"/players/{player_id}/profile-with-stats")
        assert with_stats.status_code == 200, with_stats.text
        for key in secret_keys:
            assert key not in with_stats.json()["profile"]
        assert "auth0|secret-subject" not in with_stats.text
        assert "@secret-venmo" not in with_stats.text

        availability = client.get("/players/availability/all")
        assert availability.status_code == 200
        row = next(p for p in availability.json() if p["player_id"] == player_id)
        assert row["player_name"] == name
        assert "email" not in row
        assert email not in json.dumps(row)

        app.dependency_overrides[require_admin] = lambda: {"sub": "auth0|admin"}
        try:
            private = client.get(f"/players/{player_id}")
            assert private.status_code == 200, private.text
            assert private.json()["legacy_name"] == email
        finally:
            app.dependency_overrides.pop(require_admin, None)

        db = database.SessionLocal()
        try:
            db.query(PlayerProfile).filter(PlayerProfile.id == player_id).update({"legacy_name": "Pat Cook"})
            db.commit()
        finally:
            db.close()
        rostered = client.get(f"/players/name/{name}")
        assert rostered.status_code == 200, rostered.text
        assert rostered.json()["legacy_name"] == "Pat Cook"

        anonymous = client.get("/players/member-contacts")
        assert anonymous.status_code in (401, 403)

        app.dependency_overrides[get_current_user] = lambda: _make_user(id=player_id, name=name)
        try:
            authed = client.get("/players/member-contacts")
            assert authed.status_code == 200, authed.text
            contact = next(p for p in authed.json() if p["id"] == player_id)
            assert contact["name"] == name
            assert contact["venmo_handle"] == "@secret-venmo"
            assert contact["ghin_id"] == ghin_id
            assert "preferences" not in contact
            assert "auth0|secret-subject" not in authed.text
            assert email not in authed.text
        finally:
            app.dependency_overrides.pop(get_current_user, None)


# ── POST /players ─────────────────────────────────────────────────────────────


class TestCreatePlayer:
    def test_create_player_requires_admin(self):
        resp = client.post("/players", json={"name": unique_name("Anon")})
        assert resp.status_code in (401, 403)

    def test_create_player_returns_201_or_200(self):
        payload = {"name": unique_name("Coverage"), "email": unique_email("coverage"), "handicap": 12.0}
        resp = post_player_as_admin(payload)
        assert resp.status_code in (200, 201)

    def test_create_player_response_has_id(self):
        payload = {"name": unique_name("Router"), "email": unique_email("router"), "handicap": 15.0}
        resp = post_player_as_admin(payload)
        if resp.status_code in (200, 201):
            data = resp.json()
            assert "id" in data

    def test_create_player_response_has_name(self):
        name = unique_name("NameCheck")
        payload = {"name": name, "email": unique_email("namecheck"), "handicap": 10.0}
        resp = post_player_as_admin(payload)
        if resp.status_code in (200, 201):
            assert resp.json()["name"] == name

    def test_missing_name_returns_422(self):
        resp = post_player_as_admin({"email": unique_email("noname")})
        assert resp.status_code == 422

    def test_invalid_payload_returns_422(self):
        resp = post_player_as_admin({"handicap": "not-a-number"})
        assert resp.status_code == 422


# ── GET /players/{player_id} ──────────────────────────────────────────────────


class _AsAdmin:
    """Per-player GET/PUT/DELETE are admin-only; run these as an admin."""

    def setup_method(self):
        app.dependency_overrides[require_admin] = lambda: {"sub": "auth0|admin", "email": "admin@example.com"}

    def teardown_method(self):
        app.dependency_overrides.pop(require_admin, None)


class TestGetPlayerById(_AsAdmin):
    def test_get_nonexistent_player_returns_404(self):
        resp = client.get("/players/999999")
        assert resp.status_code == 404

    def test_get_player_by_name_not_found_returns_404(self):
        resp = client.get("/players/name/NonExistentPlayerXYZ")
        assert resp.status_code == 404


# ── GET /players/{player_id}/public-profile ───────────────────────────────────


class TestPublicProfile:
    def test_public_profile_requires_no_auth(self):
        """Player profile pages are public — no Authorization header, no override."""
        create = post_player_as_admin({"name": unique_name("PublicProfile"), "handicap": 12.0})
        assert create.status_code in (200, 201)
        player_id = create.json()["id"]

        resp = client.get(f"/players/{player_id}/public-profile")
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == player_id
        assert "game_history" in body

    def test_public_profile_hides_venmo_handle(self):
        from app import database

        player_id = post_player_as_admin({"name": unique_name("VenmoProfile"), "handicap": 10.0}).json()["id"]
        db = database.SessionLocal()
        try:
            db.query(PlayerProfile).filter(PlayerProfile.id == player_id).update({"venmo_handle": "@sg-golf"})
            db.commit()
        finally:
            db.close()

        body = client.get(f"/players/{player_id}/public-profile").json()
        assert "venmo_handle" not in body
        assert "@sg-golf" not in json.dumps(body)
        assert "email" not in body

    def test_public_profile_shows_a_synced_ghin_handicap(self):
        """Steve's page reads this payload. A missing source makes 0.7 look pending."""
        from app import database

        player_id = post_player_as_admin({"name": unique_name("GhinProfile"), "handicap": 18.0}).json()["id"]
        synced = "2026-12-09T00:31:48.671620"
        db = database.SessionLocal()
        try:
            db.query(PlayerProfile).filter(PlayerProfile.id == player_id).update(
                {
                    "handicap": 0.7,
                    "handicap_source": "ghin",
                    "ghin_last_updated": synced,
                    "ghin_id": f"ghin-{player_id}",
                }
            )
            db.commit()
        finally:
            db.close()

        body = client.get(f"/players/{player_id}/public-profile").json()
        assert body["handicap"] == 0.7
        assert body["handicap_source"] == "ghin"
        assert body["ghin_last_updated"] == synced
        assert body["ghin_id"] == f"ghin-{player_id}"
        assert "venmo_handle" not in body
        assert "email" not in body

    def test_public_profile_nonexistent_player_returns_404(self):
        resp = client.get("/players/999999/public-profile")
        assert resp.status_code == 404

    def test_public_profile_exposes_hole_by_hole_only_when_present(self):
        """A round with real hole_scores (in-app/scanned) surfaces per-hole detail
        under 'holes'; a legacy-sheet-only round (hole_scores=None) does not."""
        from unittest.mock import MagicMock, patch

        from app.services.unified_data_service import UnifiedRound

        create = post_player_as_admin({"name": unique_name("HoleDetail"), "handicap": 12.0})
        player_id = create.json()["id"]

        rounds = [
            UnifiedRound(
                date="6-Apr",
                date_sortable="2026-04-06",
                group="A",
                member=create.json()["name"],
                score=4,
                location="Wing Point",
                source="database",
                game_id="8571419c-c312-4b3c-a8bd-12ee060fd056",
                hole_scores=[
                    {"hole": 2, "quarters": -1, "gross_score": 6},
                    {"hole": 1, "quarters": 2, "gross_score": 4},
                ],
            ),
            UnifiedRound(
                date="1-Apr",
                date_sortable="2026-04-01",
                group="A",
                member=create.json()["name"],
                score=-2,
                location="Wing Point",
                source="primary_sheet",
            ),
        ]
        fake_service = MagicMock()
        fake_service.get_player_history.return_value = rounds

        with patch("app.routers.players_by_id.get_unified_data_service", return_value=fake_service):
            resp = client.get(f"/players/{player_id}/public-profile")

        assert resp.status_code == 200
        history = resp.json()["game_history"]
        assert history[0]["holes"] == [
            {"hole": 1, "quarters": 2, "gross_score": 4},
            {"hole": 2, "quarters": -1, "gross_score": 6},
        ]
        assert history[1]["holes"] is None
        assert history[0]["game_id"] == "8571419c-c312-4b3c-a8bd-12ee060fd056"
        assert history[1]["game_id"] is None

    def test_public_profile_summary_counts_every_round(self):
        """Stats cover the full record. game_history stays the recent slice unless asked."""
        from unittest.mock import MagicMock, patch

        from app.services.unified_data_service import UnifiedRound

        create = post_player_as_admin({"name": unique_name("FullHistory"), "handicap": 8.0})
        player_id = create.json()["id"]
        member = create.json()["name"]

        rounds = []
        # Newest first, matching UnifiedDataService. The default response keeps 20.
        for index in range(18):
            day = 28 - index
            rounds.append(
                UnifiedRound(
                    date=f"{day}-Jun",
                    date_sortable=f"2026-06-{day:02d}",
                    group="A",
                    member=member,
                    score=1,
                    location="Wing Point",
                    source="primary_sheet",
                    score_eligible=True,
                    hole_scores=[{"hole": 1, "quarters": 1}] if index == 0 else None,
                )
            )
        rounds.append(
            UnifiedRound(
                date="10-Jun",
                date_sortable="2026-06-10",
                group="A",
                member=member,
                score=None,
                location="Wing Point",
                source="primary_sheet",
                score_eligible=True,
            )
        )
        rounds.append(
            UnifiedRound(
                date="9-Jun",
                date_sortable="2026-06-09",
                group="A",
                member=member,
                score=99,
                location="Wing Point",
                source="database",
                score_eligible=False,
            )
        )
        for day, score, holes in (
            (8, 2.5, [{"hole": 3, "quarters": 2.5}]),
            (7, 2.5, None),
            (6, 2.5, None),
        ):
            rounds.append(
                UnifiedRound(
                    date=f"{day}-Jun",
                    date_sortable=f"2026-06-{day:02d}",
                    group="B",
                    member=member,
                    score=score,
                    location="Older Course",
                    source="primary_sheet",
                    score_eligible=True,
                    hole_scores=holes,
                )
            )
        rounds.append(
            UnifiedRound(
                date="5-Jun",
                date_sortable="2026-06-05",
                group="B",
                member=member,
                score=None,
                location="Older Course",
                source="primary_sheet",
                score_eligible=False,
            )
        )
        rounds.append(
            UnifiedRound(
                date="4-Jun",
                date_sortable="2026-06-04",
                group="B",
                member=member,
                score=0,
                location="Older Course",
                source="primary_sheet",
                score_eligible=True,
            )
        )

        fake_service = MagicMock()
        fake_service.get_player_history.return_value = rounds
        fake_service.get_profile_history.return_value = rounds

        with patch("app.routers.players_by_id.get_unified_data_service", return_value=fake_service):
            limited = client.get(f"/players/{player_id}/public-profile")
            everything = client.get(f"/players/{player_id}/public-profile", params={"history_limit": 0})
            newest_five = client.get(f"/players/{player_id}/public-profile", params={"history_limit": 5})
            rejected = client.get(f"/players/{player_id}/public-profile", params={"history_limit": -1})

        assert limited.status_code == 200
        body = limited.json()
        assert len(body["game_history"]) == 20
        assert body["game_history"][0]["date"] == "2026-06-28"
        assert body["game_history"][-1]["date"] == "2026-06-09"
        assert all(row["location"] != "Older Course" for row in body["game_history"])
        # A zero and the older 2.5s change the full total; the recent slice would sum to 18.
        summary = body["history_summary"]
        assert summary == {
            "known_appearances": 25,
            "scored_rounds": 22,
            "incomplete_rounds": 3,
            "total_quarters": 25.5,
            "avg_quarters": 25.5 / 22,
            "rounds_with_hole_detail": 2,
        }
        assert "stats" in body

        assert everything.status_code == 200
        full = everything.json()
        assert len(full["game_history"]) == 25
        assert full["game_history"][-1]["date"] == "2026-06-04"
        assert full["game_history"][-1]["score"] == 0
        assert full["history_summary"] == summary

        assert newest_five.status_code == 200
        assert [row["date"] for row in newest_five.json()["game_history"]] == [
            "2026-06-28",
            "2026-06-27",
            "2026-06-26",
            "2026-06-25",
            "2026-06-24",
        ]
        assert newest_five.json()["history_summary"] == summary
        assert rejected.status_code == 422


# ── PUT /players/{player_id} ──────────────────────────────────────────────────


class TestUpdatePlayer(_AsAdmin):
    def _create_player(self, prefix="UpdateTarget"):
        resp = client.post(
            "/players", json={"name": unique_name(prefix), "email": unique_email(prefix.lower()), "handicap": 18.0}
        )
        if resp.status_code in (200, 201):
            return resp.json()["id"]
        return None

    def test_update_nonexistent_player_returns_404(self):
        resp = client.put("/players/999999", json={"name": unique_name("NewName")})
        assert resp.status_code == 404

    def test_update_player_name(self):
        pid = self._create_player("PreUpdate")
        if pid:
            new_name = unique_name("PostUpdate")
            resp = client.put(f"/players/{pid}", json={"name": new_name})
            assert resp.status_code == 200
            assert resp.json()["name"] == new_name

    def test_update_player_handicap(self):
        pid = self._create_player("HandicapUpdate")
        if pid:
            resp = client.put(f"/players/{pid}", json={"handicap": 5.0})
            assert resp.status_code == 200
            assert resp.json()["handicap"] == 5.0


# ── DELETE /players/{player_id} ───────────────────────────────────────────────


class TestDeletePlayer(_AsAdmin):
    def test_delete_nonexistent_player_returns_404(self):
        resp = client.delete("/players/999999")
        assert resp.status_code == 404

    def test_delete_player_returns_success_message(self):
        resp = client.post(
            "/players", json={"name": unique_name("DeleteMe"), "email": unique_email("deleteme"), "handicap": 20.0}
        )
        if resp.status_code in (200, 201):
            pid = resp.json()["id"]
            del_resp = client.delete(f"/players/{pid}")
            assert del_resp.status_code == 200
            assert "deleted" in str(del_resp.json()).lower() or "success" in str(del_resp.json()).lower()

    def test_delete_releases_email_and_auth0_login(self):
        """A retired duplicate must not keep blocking the person's sign-in or relink."""
        email = unique_email("dupe")
        resp = post_player_as_admin({"name": unique_name("Dupe"), "email": email, "handicap": 18.0})
        pid = resp.json()["id"]
        db = next(app.dependency_overrides.get(get_db, get_db)())
        try:
            player = db.get(PlayerProfile, pid)
            player.preferences = {"auth0_id": "auth0|dupe-login", "display_hints": True}
            db.commit()

            assert client.delete(f"/players/{pid}").status_code == 200

            db.expire_all()
            player = db.get(PlayerProfile, pid)
            assert not player.is_active
            assert player.email is None
            assert player.preferences == {"display_hints": True}
        finally:
            db.close()


class TestPerPlayerEndpointsRequireAdmin:
    """Unauthenticated callers must not read, edit, or deactivate any profile."""

    @pytest.mark.parametrize(
        ("method", "kwargs"),
        [("get", {}), ("put", {"json": {"handicap": 1.0}}), ("delete", {})],
    )
    def test_unauthenticated_request_is_rejected(self, method, kwargs):
        resp = getattr(client, method)("/players/1", **kwargs)
        assert resp.status_code in (401, 403)

    def test_non_admin_is_rejected(self):
        app.dependency_overrides[get_current_auth0_user] = lambda: {"sub": "auth0|x", "email": "player@example.com"}
        try:
            assert client.delete("/players/1").status_code == 403
        finally:
            app.dependency_overrides.pop(get_current_auth0_user, None)


# ── GET /players/{player_id}/statistics ──────────────────────────────────────


class TestPlayerStatistics:
    def test_statistics_for_nonexistent_player_returns_404(self):
        resp = client.get("/players/999999/statistics")
        assert resp.status_code == 404
