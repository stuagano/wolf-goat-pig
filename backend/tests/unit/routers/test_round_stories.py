"""Round story pages: the foursome, public comments, and who may delete one."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app

pytestmark = pytest.mark.usefixtures("mock_admin_identity")

client = TestClient(app)


def _round(member, score, group="A", location="Wing Point", date="2026-10-06", game_id=None):
    return SimpleNamespace(
        date="6-Oct",
        date_sortable=date,
        group=group,
        member=member,
        score=score,
        location=location,
        game_id=game_id,
    )


def _service(*rounds):
    service = MagicMock()
    service.get_season_rounds.return_value = list(rounds)
    service.get_all_rounds.return_value = list(rounds)
    return service


def _savepoint():
    nested = MagicMock()

    def begin_nested():
        return nested

    return begin_nested, nested


class TestRoundStory:
    @pytest.fixture(autouse=True)
    def legacy_writer_fence(self):
        # These legacy unit tests mock the entire Session. Fence semantics are
        # exercised with real sessions in social identity and migration tests.
        with patch("app.routers.round_stories.guard_writer"):
            yield

    @patch("app.routers.round_stories.profile_ids_by_member", return_value={"coulburn": 4})
    @patch("app.routers.round_stories.get_unified_data_service")
    def test_oct_6_shows_coulburn_losing_400(self, mock_service, _names):
        mock_service.return_value = _service(
            _round("Coulburn", -400),
            _round("Stuart Gano", 200),
        )
        with patch("app.routers.round_stories._comments", return_value=[]):
            resp = client.get("/data/rounds/2026-10-06/A", params={"location": "Wing Point"})

        assert resp.status_code == 200
        body = resp.json()
        coulburn = next(player for player in body["players"] if player["member"] == "Coulburn")
        assert coulburn["quarters"] == -400
        assert coulburn["player_id"] == 4
        assert body["comments"] == []

    @patch("app.routers.round_stories.profile_ids_by_member", return_value={})
    @patch("app.routers.round_stories.get_unified_data_service")
    def test_sheet_date_in_the_url_still_finds_the_round(self, mock_service, _names):
        mock_service.return_value = _service(_round("Coulburn", -400))
        with patch("app.routers.round_stories._comments", return_value=[]):
            resp = client.get("/data/rounds/6-Oct/A", params={"location": "Wing Point"})

        assert resp.status_code == 200
        body = resp.json()
        assert body["date_sortable"] == "2026-10-06"
        assert body["players"][0]["quarters"] == -400

    @patch("app.routers.round_stories.profile_ids_by_member", return_value={})
    @patch("app.routers.round_stories.get_unified_data_service")
    def test_sheet_foursome_without_a_game_id_is_still_the_round(self, mock_service, _names):
        mock_service.return_value = _service(
            _round("Mark Richardson", 124, group="B", date="2026-10-15"),
            _round("Terry Fuerst", 44, group="B", date="2026-10-15"),
            _round("Hart Williams", -100, group="B", date="2026-10-15"),
            _round("Doug McCombs", -68, group="B", date="2026-10-15"),
        )
        with patch("app.routers.round_stories._comments", return_value=[]):
            resp = client.get("/data/rounds/2026-10-15/B", params={"location": "Wing Point"})

        assert resp.status_code == 200
        body = resp.json()
        assert body["game_id"] is None
        assert body["group"] == "B"
        assert body["location"] == "Wing Point"
        assert {player["member"]: player["quarters"] for player in body["players"]} == {
            "Mark Richardson": 124,
            "Terry Fuerst": 44,
            "Hart Williams": -100,
            "Doug McCombs": -68,
        }

    @patch("app.routers.round_stories.profile_ids_by_member", return_value={})
    @patch("app.routers.round_stories.get_unified_data_service")
    def test_one_saved_game_exposes_its_card(self, mock_service, _names):
        card = "4358722d-8bf0-4991-af07-9b40cfc65fd7"
        mock_service.return_value = _service(
            _round("Coulburn", -400, game_id=card),
            _round("Stuart Gano", 200, game_id=card),
        )
        with patch("app.routers.round_stories._comments", return_value=[]):
            resp = client.get("/data/rounds/2026-10-06/A", params={"location": "Wing Point"})

        assert resp.status_code == 200
        assert resp.json()["game_id"] == card

    @pytest.mark.parametrize("other_game_id", ["9f1f3d2e-55aa-4ff0-bb42-0c7d1f9e2a31", None])
    @patch("app.routers.round_stories.profile_ids_by_member", return_value={})
    @patch("app.routers.round_stories.get_unified_data_service")
    def test_ambiguous_date_group_location_exposes_no_card(self, mock_service, _names, other_game_id):
        """This date/group/course covers more than one game, so no single card is the round's."""
        mock_service.return_value = _service(
            _round("Coulburn", -400, game_id="4358722d-8bf0-4991-af07-9b40cfc65fd7"),
            _round("Stuart Gano", 200, game_id=other_game_id),
        )
        with patch("app.routers.round_stories._comments", return_value=[]):
            resp = client.get("/data/rounds/2026-10-06/A", params={"location": "Wing Point"})

        assert resp.status_code == 200
        body = resp.json()
        assert body["game_id"] is None
        # The discussion keeps working off date/group/location.
        assert body["date_sortable"] == "2026-10-06"
        assert len(body["players"]) == 2

    @patch("app.routers.round_stories.profile_ids_by_member", return_value={})
    @patch("app.routers.round_stories.get_unified_data_service")
    def test_sheet_only_round_exposes_no_card(self, mock_service, _names):
        mock_service.return_value = _service(_round("Coulburn", -400))
        with patch("app.routers.round_stories._comments", return_value=[]):
            resp = client.get("/data/rounds/2026-10-06/A", params={"location": "Wing Point"})

        assert resp.status_code == 200
        assert resp.json()["game_id"] is None

    @patch("app.routers.round_stories.profile_ids_by_member", return_value={})
    @patch("app.routers.round_stories.get_unified_data_service")
    def test_iso_url_never_shows_a_round_from_another_year(self, mock_service, _names):
        """An ISO link names the year; a same-day round from 2025 is not it."""
        service = _service(_round("Coulburn", -400, date="2025-10-06"))
        mock_service.return_value = service

        resp = client.get("/data/rounds/2026-10-06/A", params={"location": "Wing Point"})

        assert resp.status_code == 404
        service.get_all_rounds.assert_called_once_with()

    @patch("app.routers.round_stories.profile_ids_by_member", return_value={})
    @patch("app.routers.round_stories.get_unified_data_service")
    def test_iso_url_finds_a_prior_season_round(self, mock_service, _names):
        service = _service(_round("Coulburn", -400, date="2025-10-06"))
        mock_service.return_value = service
        with patch("app.routers.round_stories._comments", return_value=[]):
            resp = client.get("/data/rounds/2025-10-06/A", params={"location": "Wing Point"})

        assert resp.status_code == 200
        assert resp.json()["date_sortable"] == "2025-10-06"
        service.get_season_rounds.assert_not_called()

    @patch("app.routers.round_stories.profile_ids_by_member", return_value={})
    @patch("app.routers.round_stories.get_unified_data_service")
    def test_display_date_url_stays_season_scoped(self, mock_service, _names):
        service = _service(_round("Coulburn", -400))
        mock_service.return_value = service
        with patch("app.routers.round_stories._comments", return_value=[]):
            resp = client.get("/data/rounds/6-Oct/A", params={"location": "Wing Point"})

        assert resp.status_code == 200
        service.get_season_rounds.assert_called_once_with()
        service.get_all_rounds.assert_not_called()

    @patch("app.routers.round_stories.get_unified_data_service")
    def test_missing_round_is_404(self, mock_service):
        mock_service.return_value = _service()
        resp = client.get("/data/rounds/2026-10-06/A")
        assert resp.status_code == 404

    @patch("app.routers.round_stories.get_unified_data_service")
    def test_signed_in_player_can_comment(self, mock_service):
        mock_service.return_value = _service(_round("Coulburn", -400))
        db = MagicMock()

        def override_db():
            yield db

        from app.database import get_db

        app.dependency_overrides[get_db] = override_db

        def refresh(comment):
            comment.id = 15

        db.refresh.side_effect = refresh
        db.query.return_value.filter.return_value.all.return_value = []
        db.begin_nested.side_effect, nested = _savepoint()
        try:
            resp = client.post(
                "/data/rounds/2026-10-06/A/comments",
                params={"location": "Wing Point"},
                json={"body": "Coulburn never recovered after the turn."},
                headers={"X-Admin-Email": "player@example.com"},
            )
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert resp.status_code == 200, resp.text
        assert resp.json()["body"] == "Coulburn never recovered after the turn."
        assert resp.json()["id"] == 15
        db.commit.assert_called_once()
        nested.commit.assert_called_once()
        nested.rollback.assert_not_called()
        db.add_all.assert_called_once_with([])

    @patch("app.routers.round_stories.get_unified_data_service")
    def test_a_comment_pings_every_other_player_on_the_site(self, mock_service):
        mock_service.return_value = _service(_round("Coulburn", -400))
        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = [(2,), (3,)]

        def refresh(comment):
            comment.id = 15

        db.refresh.side_effect = refresh
        db.begin_nested.side_effect, nested = _savepoint()

        def override_db():
            yield db

        from app.database import get_db

        app.dependency_overrides[get_db] = override_db
        try:
            resp = client.post(
                "/data/rounds/2026-10-06/A/comments",
                params={"location": "Wing Point"},
                json={"body": "Coulburn lost 400 and never recovered after the turn."},
                headers={"X-Admin-Email": "player@example.com"},
            )
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert resp.status_code == 200, resp.text
        db.commit.assert_called_once()
        nested.commit.assert_called_once()
        nested.rollback.assert_not_called()
        notes = db.add_all.call_args.args[0]
        assert [note.player_profile_id for note in notes] == [2, 3]
        assert {note.notification_type for note in notes} == {"round_comment"}
        assert "Admin Test User" in notes[0].message
        assert "Wing Point" in notes[0].message
        assert notes[0].data["path"] == "/rounds/2026-10-06/A?location=Wing%20Point"
        assert notes[0].data["location"] == "Wing Point"
        rendered = " ".join(str(arg) for arg in db.query.return_value.filter.call_args.args)
        assert "is_active" in rendered
        assert "is_ai" in rendered
        assert "player_profiles.id" in rendered

    @patch("app.routers.round_stories.get_unified_data_service")
    def test_a_failed_fan_out_still_saves_the_comment(self, mock_service):
        mock_service.return_value = _service(_round("Coulburn", -400))
        db = MagicMock()
        db.query.return_value.filter.return_value.all.side_effect = RuntimeError("bell is down")
        db.begin_nested.side_effect, nested = _savepoint()

        def refresh(comment):
            comment.id = 15

        db.refresh.side_effect = refresh

        def override_db():
            yield db

        from app.database import get_db

        app.dependency_overrides[get_db] = override_db
        try:
            resp = client.post(
                "/data/rounds/2026-10-06/A/comments",
                params={"location": "Wing Point"},
                json={"body": "The bell can fail. The note cannot."},
                headers={"X-Admin-Email": "player@example.com"},
            )
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert resp.status_code == 200, resp.text
        assert resp.json()["id"] == 15
        db.commit.assert_called_once()
        nested.rollback.assert_called_once()
        nested.commit.assert_not_called()
        db.add_all.assert_not_called()

    @patch("app.routers.round_stories.get_unified_data_service")
    def test_blank_comment_is_rejected(self, mock_service):
        mock_service.return_value = _service(_round("Coulburn", -400))
        resp = client.post(
            "/data/rounds/2026-10-06/A/comments",
            params={"location": "Wing Point"},
            json={"body": "   "},
            headers={"X-Admin-Email": "player@example.com"},
        )
        assert resp.status_code == 422

    def test_comment_requires_a_signed_in_player(self):
        from app.services.auth_service import get_current_user

        app.dependency_overrides.pop(get_current_user, None)
        resp = client.post(
            "/data/rounds/2026-10-06/A/comments",
            json={"body": "hello"},
        )
        assert resp.status_code == 401

    @patch("app.routers.round_stories.admin_role", return_value="normal")
    def test_someone_else_cannot_delete(self, _role):
        comment = SimpleNamespace(id=9, author_profile_id=123, game_id="existing-game")
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = comment

        def override_db():
            yield db

        from app.database import get_db

        app.dependency_overrides[get_db] = override_db
        try:
            resp = client.delete("/data/rounds/comments/9", headers={"X-Admin-Email": "player@example.com"})
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert resp.status_code == 403
        db.delete.assert_not_called()

    @patch("app.routers.round_stories.admin_role", return_value="admin")
    def test_admin_can_delete(self, _role):
        comment = SimpleNamespace(id=9, author_profile_id=123, game_id="existing-game")
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = comment

        def override_db():
            yield db

        from app.database import get_db

        app.dependency_overrides[get_db] = override_db
        try:
            resp = client.delete("/data/rounds/comments/9", headers={"X-Admin-Email": "stuagano@gmail.com"})
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert resp.status_code == 200
        db.delete.assert_called_once_with(comment)

    @patch("app.routers.round_stories._reactions", return_value=[])
    @patch("app.routers.round_stories.get_unified_data_service")
    def test_round_reaction_toggles_on(self, mock_service, reactions):
        mock_service.return_value = _service(_round("Coulburn", -400))
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = None

        def override_db():
            yield db

        from app.database import get_db

        app.dependency_overrides[get_db] = override_db
        try:
            resp = client.post(
                "/data/rounds/2026-10-06/A/reactions",
                params={"location": "Wing Point"},
                json={"emoji": "😭"},
                headers={"X-Admin-Email": "player@example.com"},
            )
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert resp.status_code == 200, resp.text
        added = db.add.call_args.args[0]
        assert added.emoji == "😭"
        assert added.comment_id is None
        reactions.assert_called_once()

    @patch("app.routers.round_stories._reactions", return_value=[])
    @patch("app.routers.round_stories.get_unified_data_service")
    def test_tapping_your_reaction_again_removes_it(self, mock_service, _reactions):
        mock_service.return_value = _service(_round("Coulburn", -400))
        existing = SimpleNamespace(emoji="😭", comment_id=None, profile_id=999)
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = existing

        def override_db():
            yield db

        from app.database import get_db

        app.dependency_overrides[get_db] = override_db
        try:
            resp = client.post(
                "/data/rounds/2026-10-06/A/reactions",
                params={"location": "Wing Point"},
                json={"emoji": "😭"},
                headers={"X-Admin-Email": "player@example.com"},
            )
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert resp.status_code == 200, resp.text
        db.delete.assert_called_once_with(existing)
        db.add.assert_not_called()

    @patch("app.routers.round_stories.get_unified_data_service")
    def test_unknown_emoji_is_rejected(self, mock_service):
        mock_service.return_value = _service(_round("Coulburn", -400))
        resp = client.post(
            "/data/rounds/2026-10-06/A/reactions",
            params={"location": "Wing Point"},
            json={"emoji": "🚀"},
            headers={"X-Admin-Email": "player@example.com"},
        )
        assert resp.status_code == 422

    @patch("app.routers.round_stories._comment_reactions", return_value=[])
    def test_comment_reaction_is_tied_to_that_comment(self, reactions):
        comment = SimpleNamespace(
            id=9,
            round_date="2026-10-06",
            round_group="A",
            location="Wing Point",
            author_profile_id=4,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.first.side_effect = [comment, None]

        def override_db():
            yield db

        from app.database import get_db

        app.dependency_overrides[get_db] = override_db
        try:
            resp = client.post(
                "/data/rounds/comments/9/reactions",
                json={"emoji": "🔥"},
                headers={"X-Admin-Email": "player@example.com"},
            )
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert resp.status_code == 200, resp.text
        added = db.add.call_args.args[0]
        assert added.emoji == "🔥"
        assert added.comment_id == 9
        reactions.assert_called_once()
