"""
GHIN Service for integrating with Golf Handicap Information Network

This service handles:
- Syncing player handicaps from GHIN
- Fetching recent scores
- Updating local database with GHIN data
- Joining GHIN data with existing player statistics
"""

import logging
import os
from typing import Any, cast

import httpx  # Added httpx for API calls
from sqlalchemy import and_, desc
from sqlalchemy.orm import Session

from ..models import GHINHandicapHistory, GHINScore, PlayerProfile, PlayerStatistics
from ..observability.report import report_exception
from ..utils.time import utc_now

# Note: The actual GHIN API integration would require proper authentication
# For now, we'll create a service structure that can be easily adapted
# when the official GHIN API access is available

logger = logging.getLogger(__name__)

# Name search used to call /golfer_search.json, which GHIN answers with an empty
# 204. The live name search is /golfers/search.json. That search rejects a last
# name alone: GHIN requires a state or a country, or an association_id or club_id.
_GOLFER_SEARCH_PATH = "/golfers/search.json"
# /courses.json answers with an empty body. The live course search returns
# {"courses": [...]} from SearchCourses.json. A name is enough; do not assume a country.
_COURSE_SEARCH_PATH = "/crsCourseMethods.asmx/SearchCourses.json"
_LOOKUP_REQUIREMENT = (
    "GHIN lookup requires a state or a country, or an association_id or club_id, "
    "along with the last name. None was provided, and no state or country was assumed."
)


class GHINLookupRequirementsError(ValueError):
    """Name search is missing the state, country, association, or club GHIN requires."""


def ghin_lookup_qualifier(
    *,
    state: str | None = None,
    country: str | None = None,
    association_id: str | None = None,
    club_id: str | None = None,
) -> dict[str, str]:
    """Return only the qualifiers the caller actually supplied.

    GHIN will not search on last name alone. An empty value is omitted, and this
    never fills in a state or country the caller did not type.
    """
    provided: dict[str, str] = {}
    for key, value in (
        ("state", state),
        ("country", country),
        ("association_id", association_id),
        ("club_id", club_id),
    ):
        if value is None:
            continue
        cleaned = str(value).strip()
        if not cleaned:
            continue
        provided[key] = cleaned.upper() if key in {"state", "country"} else cleaned
    if not provided:
        raise GHINLookupRequirementsError(_LOOKUP_REQUIREMENT)
    return provided


_GOLFER_PUBLIC_FIELDS = (
    "ghin",
    "ghin_number",
    "golfer_id",
    "first_name",
    "last_name",
    "middle_name",
    "handicap_index",
    "hi_display",
    "hi_value",
    "low_hi",
    "low_hi_display",
    "club_name",
    "association_name",
    "city",
    "state",
    "country",
    "status",
    "is_home_club",
    "rev_date",
)


def _public_golfer(golfer: dict[str, Any]) -> dict[str, Any]:
    """Handicap and identity only. GHIN also returns email and phone."""
    return {key: golfer[key] for key in _GOLFER_PUBLIC_FIELDS if key in golfer}


_COURSE_PUBLIC_FIELDS = (
    "CourseID",
    "CourseName",
    "FullName",
    "City",
    "State",
    "StateCode",
    "Country",
    "FacilityID",
    "FacilityName",
    "CourseStatus",
    "FacilityStatus",
    "Facilities",
)


def _public_course(course: dict[str, Any]) -> dict[str, Any]:
    """Identity fields the course picker already reads. Drop email and phone."""
    public = {key: course[key] for key in _COURSE_PUBLIC_FIELDS if key in course and key != "Facilities"}
    if "StateCode" not in public and course.get("State"):
        public["StateCode"] = course["State"]
    facilities = course.get("Facilities")
    if isinstance(facilities, list):
        public["Facilities"] = facilities
    return public


def _courses_from_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        raw = payload.get("courses") or []
    elif isinstance(payload, list):
        raw = payload
    else:
        raw = []
    return [_public_course(course) for course in raw if isinstance(course, dict)]


class GHINService:
    """Service class for GHIN integration operations."""

    def __init__(self, db: Session):
        self.db = db
        self.initialized = False
        self.ghin_username = os.getenv("GHIN_API_USER")
        self.ghin_password = os.getenv("GHIN_API_PASS")
        self.jwt_token: str | None = None  # Store JWT token
        self.GHIN_API_BASE_URL = "https://api2.ghin.com/api/v1"

    async def initialize(self):
        """Initialize GHIN service with authentication."""
        try:
            if not self.ghin_username or not self.ghin_password:
                logger.warning("GHIN credentials not configured. GHIN integration disabled.")
                return False

            GHIN_AUTH_URL = "https://api2.ghin.com/api/v1/golfer_login.json"

            headers = {
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Origin": "https://www.ghin.com",
                "Referer": "https://www.ghin.com/",
            }
            async with httpx.AsyncClient() as client:
                static_token = os.getenv("GHIN_API_STATIC_TOKEN") or "ghincom"
                auth_response = await client.post(
                    GHIN_AUTH_URL,
                    json={
                        "user": {
                            "email_or_ghin": self.ghin_username,
                            "password": self.ghin_password,
                        },
                        "source": "GHINcom",
                        "token": static_token,
                    },
                    headers=headers,
                )
                if auth_response.status_code != 200:
                    logger.error(f"GHIN login failed: {auth_response.status_code} - {auth_response.text}")
                    return False
                auth_response.raise_for_status()

                auth_data = auth_response.json()
                self.jwt_token = auth_data["golfer_user"]["golfer_user_token"]

                if self.jwt_token:
                    self.initialized = True
                    logger.info("GHIN service initialized successfully and authenticated")
                    return True
                logger.error("GHIN authentication failed: No JWT token received.")
                self.initialized = False
                return False

        except Exception as e:
            report_exception(e)
            logger.error(f"Failed to initialize GHIN service: {e}")
            self.initialized = False
            return False

    def is_available(self) -> bool:
        """Check if GHIN service is available and initialized."""
        return self.initialized

    async def sync_player_handicap(self, player_id: int) -> dict[str, Any] | None:
        """
        Sync a single player's handicap from GHIN.

        Args:
            player_id: Local player profile ID

        Returns:
            Dict with handicap data or None if failed
        """
        if not self.is_available():
            logger.error("GHIN service is not initialized or available.")
            return None

        try:
            player = self.db.query(PlayerProfile).filter(PlayerProfile.id == player_id).first()
            if not player or not player.ghin_id:
                logger.warning(f"Player {player_id} has no GHIN ID configured")
                return None

            # Use the actual GHIN API call - convert Column to str
            ghin_id_str = str(player.ghin_id)
            handicap_data = await self._fetch_handicap_from_ghin(ghin_id_str)

            if handicap_data:
                # Only overwrite the stored handicap when GHIN actually returned
                # a value; otherwise keep the last known good one (never clobber
                # it with the 18.0 placeholder on a partial/failed lookup). #320
                new_index = handicap_data.get("handicap_index")
                if new_index is not None:
                    player.handicap = new_index
                    player.handicap_source = "ghin"  # authoritative, not the default placeholder
                player.ghin_last_updated = utc_now().isoformat()

                # Store handicap history
                handicap_history = GHINHandicapHistory(
                    player_profile_id=player_id,
                    ghin_id=player.ghin_id,
                    effective_date=handicap_data.get("effective_date", utc_now().date().isoformat()),
                    handicap_index=handicap_data.get("handicap_index"),
                    revision_reason=handicap_data.get("revision_reason"),
                    scores_used_count=handicap_data.get("scores_used_count"),
                    synced_at=utc_now().isoformat(),
                )

                self.db.add(handicap_history)
                self.db.commit()

                logger.info(f"Synced handicap for player {player.name}: {handicap_data.get('handicap_index')}")
                return handicap_data

            # If handicap_data is None, return None
            return None

        except Exception as e:
            logger.error(f"Failed to sync handicap for player {player_id}: {e}")
            self.db.rollback()
            return None

    async def sync_player_scores(self, player_id: int, days_back: int = 30) -> list[dict[str, Any]]:
        """
        Sync a player's recent scores from GHIN.

        Args:
            player_id: Local player profile ID
            days_back: How many days back to fetch scores

        Returns:
            List of score records that were synced
        """
        try:
            player = self.db.query(PlayerProfile).filter(PlayerProfile.id == player_id).first()
            if not player or not player.ghin_id:
                logger.warning(f"Player {player_id} has no GHIN ID configured")
                return []

            if not self.is_available():
                logger.error("GHIN service is not initialized or available.")
                return []

            # Use the actual GHIN API call - convert Column to str
            ghin_id_str = str(player.ghin_id)
            scores_data = await self._fetch_scores_from_ghin(ghin_id_str, days_back)

            synced_scores = []
            for score_data in scores_data:
                # Check if we already have this score
                existing_score = (
                    self.db.query(GHINScore)
                    .filter(
                        and_(
                            GHINScore.player_profile_id == player_id,
                            GHINScore.ghin_id == player.ghin_id,
                            GHINScore.score_date == score_data.get("date"),
                            GHINScore.course_name == score_data.get("course"),
                        )
                    )
                    .first()
                )

                if not existing_score:
                    # Create new score record
                    ghin_score = GHINScore(
                        player_profile_id=player_id,
                        ghin_id=player.ghin_id,
                        score_date=score_data.get("date"),
                        course_name=score_data.get("course"),
                        tees=score_data.get("tees"),
                        score=score_data.get("score"),
                        course_rating=score_data.get("course_rating"),
                        slope_rating=score_data.get("slope_rating"),
                        differential=score_data.get("differential"),
                        posted=1 if score_data.get("posted", True) else 0,
                        handicap_index_at_time=score_data.get("handicap_index_at_time"),
                        synced_at=utc_now().isoformat(),
                        created_at=utc_now().isoformat(),
                        updated_at=utc_now().isoformat(),
                    )

                    self.db.add(ghin_score)
                    synced_scores.append(score_data)

            if synced_scores:
                self.db.commit()
                logger.info(f"Synced {len(synced_scores)} new scores for player {player.name}")

            return synced_scores

        except Exception as e:
            logger.error(f"Failed to sync scores for player {player_id}: {e}")
            self.db.rollback()
            return []

    async def sync_all_players_handicaps(self) -> dict[str, Any]:
        """
        Sync handicaps for all players who have GHIN IDs.

        Returns:
            Summary of sync results
        """
        try:
            players_with_ghin = (
                self.db.query(PlayerProfile)
                .filter(and_(PlayerProfile.ghin_id.isnot(None), PlayerProfile.is_active == 1))
                .all()
            )

            if not players_with_ghin:
                logger.info("No players with GHIN IDs found for sync")
                return {"total_players": 0, "synced": 0, "errors": 0}

            synced_count = 0
            error_count = 0

            for player in players_with_ghin:
                try:
                    # Convert Column to int
                    player_id_int = int(player.id)
                    result = await self.sync_player_handicap(player_id_int)
                    if result:
                        synced_count += 1
                    else:
                        error_count += 1
                except Exception as e:
                    logger.error(f"Error syncing player {player.name}: {e}")
                    error_count += 1

            summary = {
                "total_players": len(players_with_ghin),
                "synced": synced_count,
                "errors": error_count,
                "synced_at": utc_now().isoformat(),
            }

            logger.info(f"Bulk handicap sync completed: {summary}")
            return summary

        except Exception as e:
            logger.error(f"Failed to sync all player handicaps: {e}")
            return {"total_players": 0, "synced": 0, "errors": 1, "error": str(e)}

    async def search_golfers(
        self,
        last_name: str,
        first_name: str | None = None,
        page: int = 1,
        per_page: int = 10,
        *,
        state: str | None = None,
        country: str | None = None,
        association_id: str | None = None,
        club_id: str | None = None,
    ) -> dict[str, Any]:
        """Search for golfers by name using the GHIN API.

        A last name is not enough. The caller must pass a state or a country,
        or an association_id or club_id. Nothing is filled in when they do not.
        """
        qualifier = ghin_lookup_qualifier(
            state=state,
            country=country,
            association_id=association_id,
            club_id=club_id,
        )
        if not self.is_available():
            raise ConnectionError("GHIN service is not initialized or available.")

        headers = {
            "Authorization": f"Bearer {self.jwt_token}",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
            "Origin": "https://www.ghin.com",
            "Referer": "https://www.ghin.com/",
        }
        url = f"{self.GHIN_API_BASE_URL}{_GOLFER_SEARCH_PATH}"
        params: dict[str, str | int | float | bool | None] = {
            "last_name": last_name,
            "page": page,
            "per_page": per_page,
            "status": "Active",
            "sorting_criteria": "last_name_first_name",
            "order": "asc",
        }
        if first_name:
            params["first_name"] = first_name
        params.update(qualifier)

        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(url, headers=headers, params=params)
            response.raise_for_status()
            if response.status_code == 204 or not response.content:
                logger.warning(
                    "GHIN name search returned %s for %s %s",
                    response.status_code,
                    first_name or "",
                    last_name,
                )
                return {"golfers": [], "total": 0}
            payload = cast("dict[str, Any]", response.json())
            golfers = payload.get("golfers") or []
            return {
                "golfers": [_public_golfer(golfer) for golfer in golfers if isinstance(golfer, dict)],
                "total": payload.get("total", len(golfers)),
            }

    def get_player_ghin_data(self, player_id: int) -> dict[str, Any] | None:
        """
        Get comprehensive GHIN data for a player from local database.

        Args:
            player_id: Local player profile ID

        Returns:
            Dict with GHIN data or None if not found
        """
        try:
            player = self.db.query(PlayerProfile).filter(PlayerProfile.id == player_id).first()
            if not player or not player.ghin_id:
                return None

            # Get recent scores
            recent_scores = (
                self.db.query(GHINScore)
                .filter(GHINScore.player_profile_id == player_id)
                .order_by(desc(GHINScore.score_date))
                .limit(20)
                .all()
            )

            # Get handicap history
            handicap_history = (
                self.db.query(GHINHandicapHistory)
                .filter(GHINHandicapHistory.player_profile_id == player_id)
                .order_by(desc(GHINHandicapHistory.effective_date))
                .limit(10)
                .all()
            )

            return {
                "ghin_id": player.ghin_id,
                "current_handicap": player.handicap,
                "last_updated": player.ghin_last_updated,
                "recent_scores": [
                    {
                        "date": score.score_date,
                        "course": score.course_name,
                        "tees": score.tees,
                        "score": score.score,
                        "differential": score.differential,
                        "posted": bool(score.posted),
                    }
                    for score in recent_scores
                ],
                "handicap_history": [
                    {
                        "effective_date": history.effective_date,
                        "handicap_index": history.handicap_index,
                        "revision_reason": history.revision_reason,
                    }
                    for history in handicap_history
                ],
            }

        except Exception as e:
            logger.error(f"Failed to get GHIN data for player {player_id}: {e}")
            return None

    def get_leaderboard_with_ghin_data(self, limit: int = 100) -> list[dict[str, Any]]:
        """
        Get leaderboard data enhanced with GHIN information.
        Uses stored handicap data even if GHIN API is unavailable.

        Args:
            limit: Maximum number of players to return

        Returns:
            List of player records with GHIN data integrated
        """
        try:
            from .canonical_round_reads import canonical_mode

            canonical = canonical_mode(self.db)
            # Get basic leaderboard data (exclude AI players)
            query = (
                self.db.query(PlayerProfile, PlayerStatistics)
                .join(PlayerStatistics, PlayerProfile.id == PlayerStatistics.player_id)
                .filter(
                    PlayerProfile.is_active == 1,
                    PlayerProfile.is_ai == 0,  # Exclude AI players from leaderboard
                )
                .order_by(desc(PlayerStatistics.total_earnings))
            )

            if canonical:
                from .canonical_round_reads import profile_statistics_pairs

                players_with_stats = sorted(
                    profile_statistics_pairs(self.db), key=lambda pair: (-pair[1].total_earnings, pair[0].id)
                )[:limit]
            else:
                players_with_stats = query.limit(limit).all()

            enhanced_leaderboard: list[dict[str, Any]] = []
            for profile, stats in players_with_stats:
                # Calculate win percentage
                win_percentage = (stats.games_won / max(1, stats.games_played)) * 100

                # Always try to get stored GHIN data, regardless of API availability
                ghin_data = None
                if profile.ghin_id:
                    ghin_data = self.get_player_ghin_data(profile.id)

                # Calculate recent form from stored GHIN scores if available
                recent_form = "N/A"
                if ghin_data and ghin_data.get("recent_scores"):
                    recent_scores = ghin_data["recent_scores"][:5]  # Last 5 rounds
                    if len(recent_scores) >= 3:
                        # Use stored handicap for comparison if available
                        comparison_handicap = profile.handicap if profile.handicap else 18.0
                        avg_differential = sum(
                            s.get("differential", 0) for s in recent_scores if s.get("differential")
                        ) / len(recent_scores)
                        if avg_differential < comparison_handicap - 2:
                            recent_form = "Excellent"
                        elif avg_differential < comparison_handicap:
                            recent_form = "Good"
                        elif avg_differential > comparison_handicap + 2:
                            recent_form = "Poor"
                        else:
                            recent_form = "Average"

                enhanced_record = {
                    "rank": len(enhanced_leaderboard) + 1,
                    "player_name": profile.name,
                    "games_played": stats.games_played,
                    "known_participation_count": getattr(stats, "known_participation_count", stats.games_played),
                    "scored_round_count": stats.games_played,
                    "incomplete_round_count": getattr(stats, "incomplete_round_count", 0),
                    "win_percentage": round(win_percentage, 1),
                    "avg_earnings": round(stats.avg_earnings_per_hole, 2)
                    if stats.avg_earnings_per_hole is not None
                    else None,
                    "total_earnings": round(stats.total_earnings, 2),
                    "partnership_success": round(stats.partnership_success_rate * 100, 1)
                    if stats.partnership_success_rate is not None
                    else None,
                    # Always include stored handicap (last known value)
                    "handicap": profile.handicap,
                    "ghin_id": profile.ghin_id,
                    "ghin_last_updated": profile.ghin_last_updated,
                    "recent_form": recent_form,
                    "ghin_data": ghin_data,
                }

                enhanced_leaderboard.append(enhanced_record)

            return enhanced_leaderboard

        except Exception as e:
            logger.error(f"Failed to get enhanced leaderboard: {e}")
            # Rollback the transaction to clear any error state
            try:
                self.db.rollback()
            except Exception as rollback_error:
                logger.warning(f"Failed to rollback transaction: {rollback_error}")

            # Even on error, try to return basic leaderboard structure with stored handicaps
            try:
                from .player_service import PlayerService

                player_service = PlayerService(self.db)
                basic_leaderboard = player_service.get_leaderboard(limit=limit)

                # Add stored handicap data to basic leaderboard
                # Wrap each query in try-except to prevent cascading failures
                for player in basic_leaderboard:
                    try:
                        profile = self.db.query(PlayerProfile).filter(PlayerProfile.name == player.player_name).first()
                        if profile:
                            # Use setattr to add attributes dynamically to LeaderboardEntry
                            player.handicap = profile.handicap
                            player.ghin_id = profile.ghin_id
                            player.ghin_last_updated = profile.ghin_last_updated
                    except Exception as query_error:
                        logger.warning(f"Failed to query profile for player {player.player_name}: {query_error}")
                        # Rollback transaction to clear error state before continuing
                        try:
                            self.db.rollback()
                        except Exception as rollback_error:
                            logger.warning(f"Failed to rollback after query error: {rollback_error}")
                        # Continue with next player even if this one fails
                        continue

                return [dict(vars(player)) for player in basic_leaderboard]
            except Exception as fallback_error:
                logger.error(f"Failed to get fallback leaderboard: {fallback_error}")
                # Ensure transaction is rolled back before returning
                try:
                    self.db.rollback()
                except Exception as rollback_error:
                    logger.debug(f"Rollback failed: {rollback_error}")
                return []

    async def search_courses(self, name: str) -> dict[str, Any]:
        """Search for golf courses by name via GHIN API."""
        if not self.jwt_token:
            raise ConnectionError("GHIN service not authenticated")
        headers = {
            "Authorization": f"Bearer {self.jwt_token}",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
            "Origin": "https://www.ghin.com",
            "Referer": "https://www.ghin.com/",
        }
        params = {"name": name}
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{self.GHIN_API_BASE_URL}{_COURSE_SEARCH_PATH}",
                headers=headers,
                params=params,
            )
            logger.info("GHIN course search %s → %d", name, resp.status_code)
            if resp.status_code >= 400:
                resp.raise_for_status()
            if resp.status_code == 204 or not resp.content:
                return {"courses": []}
            resp.raise_for_status()
            return {"courses": _courses_from_payload(resp.json())}

    async def post_score(
        self,
        ghin_id: str,
        course_id: int,
        tee_set_rating_id: int,
        gross_score: int,
        played_at: str,
        number_of_holes: int = 18,
    ) -> dict[str, Any]:
        """Post a score to GHIN on behalf of the authenticated golfer."""
        if not self.jwt_token:
            raise ConnectionError("GHIN service not authenticated")
        headers = {
            "Authorization": f"Bearer {self.jwt_token}",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
            "Origin": "https://www.ghin.com",
            "Referer": "https://www.ghin.com/",
        }
        body = {
            "score": {
                "golfer_id": int(ghin_id),
                "course_id": course_id,
                "tee_set_rating_id": tee_set_rating_id,
                "played_at": played_at,
                "number_of_holes": number_of_holes,
                "gross_score": gross_score,
                "adjusted_gross_score": gross_score,
                "score_type": "H",
                "is_tournament": False,
                "stat_track_flag": False,
            }
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self.GHIN_API_BASE_URL}/scores.json",
                headers=headers,
                json=body,
            )
            logger.info("GHIN score post ghin=%s → %d: %s", ghin_id, resp.status_code, resp.text[:300])
            resp.raise_for_status()
            return cast("dict[str, Any]", resp.json())

    # GHIN API Integration - Now supports real API calls

    async def _fetch_handicap_from_ghin(self, ghin_id: str) -> dict[str, Any] | None:
        """Fetch handicap from GHIN API."""
        logger.info(f"Fetching handicap for GHIN ID {ghin_id}")

        try:
            # Use environment-based GHIN integration
            if (os.getenv("ENABLE_GHIN_INTEGRATION") or "false").lower() != "true":
                logger.info("GHIN integration disabled, returning None")
                return None

            if not self.jwt_token:
                logger.error("GHIN JWT token not available")
                return None

            headers = {"Authorization": f"Bearer {self.jwt_token}"}
            url = f"{self.GHIN_API_BASE_URL}/golfers.json"
            params = {
                "golfer_id": ghin_id,
                "status": "Active",
                "from_ghin": "true",
                "per_page": "25",
                "page": "1",
                "includeLowHandicapIndex": "true",
                "source": "GHINcom",
            }

            async with httpx.AsyncClient() as client:
                response = await client.get(url, headers=headers, params=params, timeout=10.0)
                response.raise_for_status()
                data = response.json()

                logger.info(f"Raw GHIN API response for {ghin_id}: {data}")

                # Response is {"golfers": [...]} array format
                golfers = data.get("golfers", [])
                if not golfers:
                    logger.warning(f"No golfer found in GHIN for ID {ghin_id}")
                    return None

                golfer = golfers[0]
                handicap_index = golfer.get("handicap_index") or golfer.get("HiValue") or golfer.get("hi_value")
                return {
                    "ghin_id": ghin_id,
                    "handicap_index": handicap_index,
                    "name": golfer.get("display_name")
                    or f"{golfer.get('first_name', '')} {golfer.get('last_name', '')}".strip()
                    or "Unknown",
                    "last_updated": golfer.get("rev_date") or golfer.get("last_revised_date"),
                    "low_handicap_index": golfer.get("low_hi"),
                    "status": "active",
                }

        except Exception as e:
            logger.error(f"GHIN API call failed for {ghin_id}: {e}")
            return None

    async def _get_mock_handicap_data(self, ghin_id: str) -> dict[str, Any]:
        """Return mock handicap data for development/fallback"""
        # Generate consistent mock data based on GHIN ID
        mock_handicaps = {
            "1234567": {"handicap": 12.5, "name": "Sam Wilson"},
            "2345678": {"handicap": 8.2, "name": "Gary Peterson"},
            "3456789": {"handicap": 15.8, "name": "Bernard Thompson"},
            "4567890": {"handicap": 22.1, "name": "Mike Johnson"},
        }

        mock_data = mock_handicaps.get(ghin_id, {"handicap": 18.0, "name": f"Player {ghin_id[-3:]}"})

        return {
            "ghin_id": ghin_id,
            "handicap": mock_data["handicap"],
            "name": mock_data["name"],
            "last_updated": "2024-01-01",
            "status": "mock_data",
        }

    async def _fetch_scores_from_ghin(self, ghin_id: str, days_back: int) -> list[dict[str, Any]]:
        """Fetch scores from GHIN API."""
        logger.info(f"Fetching scores for GHIN ID {ghin_id} ({days_back} days)")

        headers = {"Authorization": f"Bearer {self.jwt_token}"}
        url = f"{self.GHIN_API_BASE_URL}/golfers/{ghin_id}/scores.json?days_back={days_back}"

        async with httpx.AsyncClient() as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            return cast("list[dict[str, Any]]", response.json())
