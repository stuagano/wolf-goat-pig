"""
Unit tests for GHINService

Tests GHIN (Golf Handicap Information Network) integration.
"""

from datetime import datetime
from unittest.mock import AsyncMock, Mock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, PlayerProfile
from app.services.ghin_service import GHINLookupRequirementsError, GHINService

# Test database setup
TEST_DATABASE_URL = "sqlite:///./test_ghin.db"
engine = create_engine(TEST_DATABASE_URL, connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture
def db():
    """Create a test database session."""
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)


class TestGHINServiceInitialization:
    """Test GHIN service initialization"""

    def test_service_initialization(self, db):
        """Test service initializes with database session"""
        service = GHINService(db)

        assert service.db is db
        assert service.initialized is False
        assert service.jwt_token is None

    @patch.dict("os.environ", {}, clear=True)
    def test_no_credentials_configured(self, db):
        """Test service handles missing credentials"""
        service = GHINService(db)

        assert service.ghin_username is None
        assert service.ghin_password is None


class TestGHINAvailability:
    """Test GHIN service availability"""

    def test_is_available_not_initialized(self, db):
        """Test service reports unavailable when not initialized"""
        service = GHINService(db)

        assert service.is_available() is False

    def test_is_available_after_initialization(self, db):
        """Test service reports available after successful init"""
        service = GHINService(db)
        service.initialized = True

        assert service.is_available() is True


class TestGHINAuthentication:
    """Test GHIN authentication"""

    @pytest.mark.asyncio
    @patch.dict("os.environ", {"GHIN_API_USER": "test_user", "GHIN_API_PASS": "test_pass"})
    @patch("httpx.AsyncClient")
    async def test_initialize_success(self, mock_client, db):
        """Test successful GHIN authentication"""
        service = GHINService(db)

        # Mock successful authentication response
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"golfer_user": {"golfer_user_token": "test_jwt_token_123"}}
        mock_response.raise_for_status = Mock()

        mock_client_instance = AsyncMock()
        mock_client_instance.post.return_value = mock_response
        mock_client.return_value.__aenter__.return_value = mock_client_instance

        result = await service.initialize()

        assert result is True
        assert service.initialized is True
        assert service.jwt_token == "test_jwt_token_123"

    @pytest.mark.asyncio
    @patch.dict("os.environ", {}, clear=True)
    async def test_initialize_no_credentials(self, db):
        """Test initialization without credentials"""
        service = GHINService(db)

        result = await service.initialize()

        assert result is False
        assert service.initialized is False

    @pytest.mark.asyncio
    @patch.dict("os.environ", {"GHIN_API_USER": "test_user", "GHIN_API_PASS": "wrong_pass"})
    @patch("httpx.AsyncClient")
    async def test_initialize_auth_failure(self, mock_client, db):
        """Test failed authentication"""
        service = GHINService(db)

        # Mock failed authentication
        mock_client_instance = AsyncMock()
        mock_client_instance.post.side_effect = Exception("Auth failed")
        mock_client.return_value.__aenter__.return_value = mock_client_instance

        result = await service.initialize()

        assert result is False
        assert service.initialized is False


class TestSyncPlayerHandicap:
    """Test player handicap syncing"""

    @pytest.mark.asyncio
    async def test_sync_handicap_service_not_available(self, db):
        """Test sync when service is not available"""
        service = GHINService(db)

        result = await service.sync_player_handicap(player_id=1)

        assert result is None

    @pytest.mark.asyncio
    async def test_sync_handicap_player_no_ghin_id(self, db):
        """Test sync for player without GHIN ID"""
        service = GHINService(db)
        service.initialized = True

        # Create player without GHIN ID
        player = PlayerProfile(
            name="Test Player",
            email="test@example.com",
            handicap=15.0,
            ghin_id=None,
            created_at=datetime.now().isoformat(),
        )
        db.add(player)
        db.commit()

        result = await service.sync_player_handicap(player_id=player.id)

        assert result is None

    @pytest.mark.asyncio
    async def test_sync_handicap_success(self, db):
        """Test successful handicap sync"""
        service = GHINService(db)
        service.initialized = True
        service.jwt_token = "test_token"

        # Create player with GHIN ID
        player = PlayerProfile(
            name="Test Player",
            email="test@example.com",
            handicap=15.0,
            ghin_id="1234567",
            created_at=datetime.now().isoformat(),
        )
        db.add(player)
        db.commit()

        # Mock the GHIN API call
        with patch.object(service, "_fetch_handicap_from_ghin", new_callable=AsyncMock) as mock_fetch:
            mock_fetch.return_value = {
                "handicap_index": 14.2,
                "last_updated": datetime.now().isoformat(),
            }

            await service.sync_player_handicap(player_id=player.id)

            # Should call the fetch method
            mock_fetch.assert_called_once()

        # A successful sync persists the authoritative value AND marks its source
        # as "ghin" so the UI stops showing it as an unknown/default. See #320.
        db.refresh(player)
        assert player.handicap == 14.2
        assert player.handicap_source == "ghin"

    @pytest.mark.asyncio
    async def test_sync_handicap_missing_index_does_not_clobber(self, db):
        """A partial GHIN response (no handicap_index) must not overwrite the
        last known good handicap with the placeholder. See issue #320."""
        service = GHINService(db)
        service.initialized = True
        service.jwt_token = "test_token"

        player = PlayerProfile(
            name="Keep My Handicap",
            email="keep@example.com",
            handicap=9.9,
            handicap_source="ghin",
            ghin_id="7654321",
            created_at=datetime.now().isoformat(),
        )
        db.add(player)
        db.commit()

        with patch.object(service, "_fetch_handicap_from_ghin", new_callable=AsyncMock) as mock_fetch:
            mock_fetch.return_value = {"handicap_index": None, "last_updated": datetime.now().isoformat()}
            await service.sync_player_handicap(player_id=player.id)

        db.refresh(player)
        assert player.handicap == 9.9  # unchanged


class TestGHINConfiguration:
    """Test GHIN configuration"""

    @patch.dict("os.environ", {"GHIN_API_USER": "user", "GHIN_API_PASS": "pass"})
    def test_env_var_loading(self, db):
        """Test environment variables are loaded"""
        service = GHINService(db)

        assert service.ghin_username == "user"
        assert service.ghin_password == "pass"

    def test_api_base_url(self, db):
        """Test API base URL is set"""
        service = GHINService(db)

        assert service.GHIN_API_BASE_URL == "https://api2.ghin.com/api/v1"


class TestGHINGolferSearch:
    """Name search hits the current GHIN path and does not return contact fields."""

    @pytest.mark.asyncio
    async def test_search_uses_golfers_search_and_hides_contact_fields(self, db):
        service = GHINService(db)
        service.initialized = True
        service.jwt_token = "test_token"
        response = Mock()
        response.status_code = 200
        response.content = b"{}"
        response.raise_for_status = Mock()
        response.json.return_value = {
            "golfers": [
                {
                    "ghin": "1111111",
                    "first_name": "Patrick",
                    "last_name": "Cook",
                    "handicap_index": "8.4",
                    "club_name": "Wing Point Golf & Country Club",
                    "state": "WA",
                    "email": "secret@example.com",
                    "phone_number": "555-0100",
                }
            ]
        }
        client = AsyncMock()
        client.get = AsyncMock(return_value=response)
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)

        with patch("app.services.ghin_service.httpx.AsyncClient", return_value=client):
            result = await service.search_golfers("Cook", "Patrick", 1, 10, state="wa")

        url = client.get.await_args.args[0]
        params = client.get.await_args.kwargs["params"]
        assert url == "https://api2.ghin.com/api/v1/golfers/search.json"
        assert params["last_name"] == "Cook"
        assert params["first_name"] == "Patrick"
        assert params["state"] == "WA"
        assert "country" not in params
        assert params["status"] == "Active"
        assert "from_ghin" not in params
        assert result["golfers"] == [
            {
                "ghin": "1111111",
                "first_name": "Patrick",
                "last_name": "Cook",
                "handicap_index": "8.4",
                "club_name": "Wing Point Golf & Country Club",
                "state": "WA",
            }
        ]
        assert result["total"] == 1

    @pytest.mark.asyncio
    async def test_empty_ghin_response_is_no_golfers(self, db):
        service = GHINService(db)
        service.initialized = True
        service.jwt_token = "test_token"
        response = Mock()
        response.status_code = 204
        response.content = b""
        response.raise_for_status = Mock()
        client = AsyncMock()
        client.get = AsyncMock(return_value=response)
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)

        with patch("app.services.ghin_service.httpx.AsyncClient", return_value=client):
            result = await service.search_golfers("Smith", state="WA")

        assert result == {"golfers": [], "total": 0}

    @pytest.mark.asyncio
    async def test_search_sends_country_when_that_is_what_the_caller_supplied(self, db):
        service = GHINService(db)
        service.initialized = True
        service.jwt_token = "test_token"
        response = Mock()
        response.status_code = 200
        response.content = b"{}"
        response.raise_for_status = Mock()
        response.json.return_value = {"golfers": [], "total": 0}
        client = AsyncMock()
        client.get = AsyncMock(return_value=response)
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)

        with patch("app.services.ghin_service.httpx.AsyncClient", return_value=client):
            await service.search_golfers("Cook", "Patrick", country="usa")

        params = client.get.await_args.kwargs["params"]
        assert params["country"] == "USA"
        assert "state" not in params

    @pytest.mark.asyncio
    async def test_search_does_not_invent_a_state_when_omitted(self, db):
        service = GHINService(db)
        service.initialized = True
        service.jwt_token = "test_token"

        with (
            patch("app.services.ghin_service.httpx.AsyncClient") as client_cls,
            pytest.raises(GHINLookupRequirementsError) as raised,
        ):
            await service.search_golfers("Cook", "Patrick")

        message = str(raised.value)
        assert "state" in message
        assert "country" in message
        assert "no state or country was assumed" in message
        client_cls.assert_not_called()

    @pytest.mark.asyncio
    async def test_blank_state_is_treated_as_omitted(self, db):
        service = GHINService(db)
        service.initialized = True
        service.jwt_token = "test_token"

        with (
            patch("app.services.ghin_service.httpx.AsyncClient") as client_cls,
            pytest.raises(GHINLookupRequirementsError),
        ):
            await service.search_golfers("Cook", state="   ")

        client_cls.assert_not_called()


class TestGHINCourseSearch:
    """Course search hits SearchCourses.json and returns the courses in the body."""

    @pytest.mark.asyncio
    async def test_search_parses_a_non_empty_course_response(self, db):
        service = GHINService(db)
        service.initialized = True
        service.jwt_token = "test_token"
        response = Mock()
        response.status_code = 200
        response.content = b"{}"
        response.raise_for_status = Mock()
        response.json.return_value = {
            "courses": [
                {
                    "CourseID": 13995,
                    "CourseName": "Wing Point",
                    "FullName": "Wing Point Golf & Country Club",
                    "City": "Bainbridge Island",
                    "State": "US-WA",
                    "Email": "secret@example.com",
                    "Telephone": "555-0100",
                }
            ]
        }
        client = AsyncMock()
        client.get = AsyncMock(return_value=response)
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)

        with patch("app.services.ghin_service.httpx.AsyncClient", return_value=client):
            result = await service.search_courses("Wing Point")

        url = client.get.await_args.args[0]
        params = client.get.await_args.kwargs["params"]
        assert url == "https://api2.ghin.com/api/v1/crsCourseMethods.asmx/SearchCourses.json"
        assert params == {"name": "Wing Point"}
        assert result["courses"] == [
            {
                "CourseID": 13995,
                "CourseName": "Wing Point",
                "FullName": "Wing Point Golf & Country Club",
                "City": "Bainbridge Island",
                "State": "US-WA",
                "StateCode": "US-WA",
            }
        ]
