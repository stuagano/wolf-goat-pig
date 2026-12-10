"""
Player Profile Management Service

This service handles all player profile operations including:
- Profile creation, retrieval, update, and deletion
- Profile statistics management
- Game result tracking
- Achievement system
- Performance analytics
"""

import logging
from typing import Any

from sqlalchemy import and_, desc
from sqlalchemy.orm import Session

from ..models import GamePlayerResult, PlayerAchievement, PlayerProfile, PlayerStatistics
from ..schemas import (
    GamePlayerResultCreate,
    LeaderboardEntry,
    PlayerPerformanceAnalytics,
    PlayerProfileCreate,
    PlayerProfileResponse,
    PlayerProfileUpdate,
    PlayerStatisticsResponse,
)
from ..utils.time import utc_now

logger = logging.getLogger(__name__)


def release_identity_and_retire(player: PlayerProfile) -> None:
    """Deactivate a profile and free its identity (email, login, GHIN, admin). Caller commits.

    An inactive profile that still holds an email/Auth0 ID blocks that person's
    sign-in and any relink to their real profile.
    """
    player.is_active = 0
    player.ghin_id = None
    player.email = None
    player.preferences = {k: v for k, v in (player.preferences or {}).items() if k != "auth0_id"}
    player.admin_granted = 0
    player.admin_granted_by = None
    player.admin_granted_at = None


class PlayerService:
    """Service class for player profile management operations."""

    def __init__(self, db: Session):
        self.db = db

    # Profile Management
    def create_player_profile(self, profile_data: PlayerProfileCreate) -> PlayerProfileResponse:
        """Create a new player profile with default statistics."""
        try:
            # Check if player name already exists
            existing_player = self.db.query(PlayerProfile).filter(PlayerProfile.name == profile_data.name).first()

            if existing_player:
                raise ValueError(f"Player with name '{profile_data.name}' already exists")

            # Create player profile. This path is admin/manual creation, so the
            # supplied handicap is treated as manually set (not the 18.0
            # unknown/pending placeholder). See issue #320.
            player_profile = PlayerProfile(
                name=profile_data.name,
                handicap=profile_data.handicap,
                handicap_source="manual",
                avatar_url=profile_data.avatar_url,
                created_at=utc_now().isoformat(),
                preferences=profile_data.preferences
                or {
                    "ai_difficulty": "medium",
                    "preferred_game_modes": ["wolf_goat_pig"],
                    "preferred_player_count": 4,
                    "betting_style": "conservative",
                    "display_hints": True,
                },
            )

            self.db.add(player_profile)
            self.db.flush()  # Get the ID before committing

            # Create initial statistics record
            player_stats = PlayerStatistics(player_id=player_profile.id, last_updated=utc_now().isoformat())

            self.db.add(player_stats)
            self.db.commit()
            self.db.refresh(player_profile)

            logger.info(f"Created player profile for {profile_data.name} with ID {player_profile.id}")

            return PlayerProfileResponse.model_validate(player_profile)  # type: ignore[no-any-return]

        except Exception as e:
            self.db.rollback()
            logger.error(f"Error creating player profile: {e}")
            raise

    def get_player_profile(self, player_id: int) -> PlayerProfileResponse | None:
        """Get a player profile by ID."""
        try:
            player = (
                self.db.query(PlayerProfile)
                .filter(and_(PlayerProfile.id == player_id, PlayerProfile.is_active == 1))
                .first()
            )

            if player:
                return PlayerProfileResponse.model_validate(player)  # type: ignore[no-any-return]
            return None

        except Exception as e:
            logger.error(f"Error getting player profile {player_id}: {e}")
            raise

    def get_player_profile_by_name(self, name: str) -> PlayerProfileResponse | None:
        """Get a player profile by name."""
        try:
            player = (
                self.db.query(PlayerProfile)
                .filter(and_(PlayerProfile.name == name, PlayerProfile.is_active == 1))
                .first()
            )

            if player:
                return PlayerProfileResponse.model_validate(player)  # type: ignore[no-any-return]
            return None

        except Exception as e:
            logger.error(f"Error getting player profile by name {name}: {e}")
            raise

    def get_all_player_profiles(self, active_only: bool = True) -> list[PlayerProfileResponse]:
        """Get all player profiles."""
        try:
            query = self.db.query(PlayerProfile)
            if active_only:
                query = query.filter(PlayerProfile.is_active == 1)

            players = query.order_by(PlayerProfile.last_played.desc(), PlayerProfile.name).all()
            return [PlayerProfileResponse.model_validate(player) for player in players]

        except Exception as e:
            logger.error(f"Error getting all player profiles: {e}")
            raise

    def update_player_profile(self, player_id: int, update_data: PlayerProfileUpdate) -> PlayerProfileResponse | None:
        """Update a player profile."""
        try:
            player = (
                self.db.query(PlayerProfile)
                .filter(and_(PlayerProfile.id == player_id, PlayerProfile.is_active == 1))
                .first()
            )

            if not player:
                return None

            # Update fields that are provided
            if update_data.name is not None:
                # Check for name conflicts (excluding current player)
                existing_player = (
                    self.db.query(PlayerProfile)
                    .filter(
                        and_(
                            PlayerProfile.name == update_data.name,
                            PlayerProfile.id != player_id,
                        )
                    )
                    .first()
                )
                if existing_player:
                    raise ValueError(f"Player with name '{update_data.name}' already exists")
                player.name = update_data.name

            if update_data.handicap is not None:
                player.handicap = update_data.handicap

            if update_data.avatar_url is not None:
                player.avatar_url = update_data.avatar_url

            if update_data.email is not None:
                player.email = update_data.email

            if "ghin_id" in update_data.model_fields_set:
                new_ghin = update_data.ghin_id or None
                if new_ghin:
                    # Clear this GHIN from any other record to avoid unique constraint violations
                    # (e.g. orphaned soft-deleted duplicates)
                    self.db.query(PlayerProfile).filter(
                        PlayerProfile.ghin_id == new_ghin,
                        PlayerProfile.id != player_id,
                    ).update({"ghin_id": None})
                player.ghin_id = new_ghin

            if update_data.preferences is not None:
                player.preferences = update_data.preferences

            if update_data.last_played is not None:
                player.last_played = update_data.last_played

            self.db.commit()
            self.db.refresh(player)

            logger.info(f"Updated player profile {player_id}")
            return PlayerProfileResponse.model_validate(player)  # type: ignore[no-any-return]

        except Exception as e:
            self.db.rollback()
            logger.error(f"Error updating player profile {player_id}: {e}")
            raise

    def delete_player_profile(self, player_id: int) -> bool:
        """Soft delete a player profile (mark as inactive)."""
        try:
            player = self.db.query(PlayerProfile).filter(PlayerProfile.id == player_id).first()
            if not player:
                return False

            release_identity_and_retire(player)
            self.db.commit()

            logger.info(f"Deleted (deactivated) player profile {player_id}")
            return True

        except Exception as e:
            self.db.rollback()
            logger.error(f"Error deleting player profile {player_id}: {e}")
            raise

    # Statistics Management
    def get_player_statistics(
        self,
        player_id: int,
        *,
        rounds: list | None = None,
        canonical: bool | None = None,
    ) -> PlayerStatisticsResponse | None:
        """Get player statistics.

        Rounds played and total quarters come from the current season, the same
        total as the profile card. The stored row still supplies detail fields
        and is not rewritten by this read. ``rounds`` is the aliased career list
        when the caller already loaded it.
        """
        try:
            from .canonical_round_reads import canonical_mode, profile_statistics
            from .round_totals import apply_scored_totals, scored_round_totals

            if canonical is None:
                canonical = canonical_mode(self.db)
            if canonical:
                stats = profile_statistics(self.db, player_id).get(player_id)
                return PlayerStatisticsResponse.model_validate(stats) if stats else None

            stored = self.db.query(PlayerStatistics).filter(PlayerStatistics.player_id == player_id).first()
            totals = scored_round_totals(self.db, player_id, rounds=rounds, canonical=canonical)
            if stored is None and totals is None:
                return None
            if stored is None:
                response = PlayerStatisticsResponse(
                    id=0,
                    player_id=player_id,
                    games_played=0,
                    games_won=0,
                    total_earnings=0.0,
                    holes_played=None,
                    holes_won=None,
                    avg_earnings_per_hole=None,
                    betting_success_rate=None,
                    successful_bets=None,
                    total_bets=None,
                    partnership_success_rate=None,
                    partnerships_formed=None,
                    partnerships_won=None,
                    solo_attempts=None,
                    solo_wins=None,
                    favorite_game_mode="wolf_goat_pig",
                    preferred_player_count=4,
                    last_updated="",
                )
            else:
                response = PlayerStatisticsResponse.model_validate(stored)
            if totals is not None:
                apply_scored_totals(response, totals)
            return response

        except Exception as e:
            logger.error(f"Error getting player statistics {player_id}: {e}")
            raise

    def update_last_played(self, player_id: int) -> None:
        """Update the last played timestamp for a player."""
        try:
            player = self.db.query(PlayerProfile).filter(PlayerProfile.id == player_id).first()
            if player:
                player.last_played = utc_now().isoformat()
                self.db.commit()

        except Exception as e:
            logger.error(f"Error updating last played for player {player_id}: {e}")
            raise

    # Game Results and Statistics Updates
    def record_game_result(self, game_result: GamePlayerResultCreate) -> bool:
        """Record a game result and update player statistics."""
        from .round_writes import writer_mode

        if writer_mode(self.db) == "canonical":
            # This old DTO carries no source/request/slot identity. It may replay
            # an accepted participant, never append or bypass reconciliation.
            result = (
                self.db.query(GamePlayerResult)
                .filter_by(
                    game_record_id=game_result.game_record_id,
                    player_profile_id=game_result.player_profile_id,
                    is_retracted=False,
                )
                .one_or_none()
            )
            from .canonical_round_reads import accepted_rows

            accepted, _ = accepted_rows(self.db)
            if (
                result is None
                or result.id not in {row.id for _, row in accepted}
                or result.total_earnings != game_result.total_earnings
            ):
                raise ValueError("Use the canonical final-result writer with stable participant identity")
            from .canonical_round_reads import rebuild_player_statistics

            rebuild_player_statistics(self.db, game_result.player_profile_id)
            self.db.commit()
            return True
        try:
            # Create game player result record
            result_record = GamePlayerResult(**game_result.model_dump())
            result_record.created_at = utc_now().isoformat()
            self.db.add(result_record)

            # Update player statistics
            self._update_player_statistics_from_game(game_result)

            # Keep the configuration fence until the result/statistics commit;
            # update_last_played() commits internally and would release it early.
            player = self.db.get(PlayerProfile, game_result.player_profile_id)
            if player:
                player.last_played = utc_now().isoformat()

            self.db.commit()
            logger.info(f"Recorded game result for player {game_result.player_profile_id}")
            return True

        except Exception as e:
            self.db.rollback()
            logger.error(f"Error recording game result: {e}")
            raise

    def _update_player_statistics_from_game(self, game_result: GamePlayerResultCreate) -> None:
        """Update player statistics based on a completed game."""
        stats = (
            self.db.query(PlayerStatistics).filter(PlayerStatistics.player_id == game_result.player_profile_id).first()
        )

        if not stats:
            # Create new statistics record if none exists
            stats = PlayerStatistics(player_id=game_result.player_profile_id)
            self.db.add(stats)
            self.db.flush()

        # Update game counts
        stats.games_played = int(stats.games_played) + 1
        if game_result.final_position == 1:
            stats.games_won = int(stats.games_won) + 1

        # Update earnings
        stats.total_earnings = float(stats.total_earnings) + game_result.total_earnings
        stats.holes_played = int(stats.holes_played) + len(game_result.hole_scores or {})
        stats.holes_won = int(stats.holes_won) + game_result.holes_won

        # Calculate average earnings per hole
        if int(stats.holes_played) > 0:
            stats.avg_earnings_per_hole = float(stats.total_earnings) / int(stats.holes_played)

        # Update betting statistics
        stats.successful_bets = int(stats.successful_bets) + game_result.successful_bets
        stats.total_bets = int(stats.total_bets) + game_result.total_bets
        if int(stats.total_bets) > 0:
            stats.betting_success_rate = float(stats.successful_bets) / int(stats.total_bets)

        # Update partnership statistics
        stats.partnerships_formed = int(stats.partnerships_formed) + game_result.partnerships_formed
        stats.partnerships_won = int(stats.partnerships_won) + game_result.partnerships_won
        if int(stats.partnerships_formed) > 0:
            stats.partnership_success_rate = float(stats.partnerships_won) / int(stats.partnerships_formed)

        # Update solo statistics
        stats.solo_attempts = int(stats.solo_attempts) + game_result.solo_attempts
        stats.solo_wins = int(stats.solo_wins) + game_result.solo_wins

        # Update special event statistics
        # Ping pong tracking
        ping_pongs = getattr(game_result, "ping_pongs", 0) or 0
        ping_pongs_won = getattr(game_result, "ping_pongs_won", 0) or 0
        stats.ping_pong_count = int(stats.ping_pong_count or 0) + ping_pongs
        stats.ping_pong_wins = int(stats.ping_pong_wins or 0) + ping_pongs_won

        # Invisible aardvark tracking
        invisible_holes = getattr(game_result, "invisible_aardvark_holes", 0) or 0
        invisible_wins = getattr(game_result, "invisible_aardvark_holes_won", 0) or 0
        stats.invisible_aardvark_appearances = int(stats.invisible_aardvark_appearances or 0) + invisible_holes
        stats.invisible_aardvark_wins = int(stats.invisible_aardvark_wins or 0) + invisible_wins

        # Specific solo type tracking (The Duncan, The Tunkarri, Big Dick)
        duncan_attempts = getattr(game_result, "duncan_attempts", 0) or 0
        duncan_wins = getattr(game_result, "duncan_wins", 0) or 0
        stats.duncan_attempts = int(stats.duncan_attempts or 0) + duncan_attempts
        stats.duncan_wins = int(stats.duncan_wins or 0) + duncan_wins

        tunkarri_attempts = getattr(game_result, "tunkarri_attempts", 0) or 0
        tunkarri_wins = getattr(game_result, "tunkarri_wins", 0) or 0
        stats.tunkarri_attempts = int(stats.tunkarri_attempts or 0) + tunkarri_attempts
        stats.tunkarri_wins = int(stats.tunkarri_wins or 0) + tunkarri_wins

        big_dick_attempts = getattr(game_result, "big_dick_attempts", 0) or 0
        big_dick_wins = getattr(game_result, "big_dick_wins", 0) or 0
        stats.big_dick_attempts = int(stats.big_dick_attempts or 0) + big_dick_attempts
        stats.big_dick_wins = int(stats.big_dick_wins or 0) + big_dick_wins

        # Update score performance statistics (eagles, birdies, pars, bogeys, etc.)
        if game_result.performance_metrics:
            score_perf = game_result.performance_metrics.get("score_performance", {})
            stats.eagles += score_perf.get("eagles", 0)
            stats.birdies += score_perf.get("birdies", 0)
            stats.pars += score_perf.get("pars", 0)
            stats.bogeys += score_perf.get("bogeys", 0)
            stats.double_bogeys += score_perf.get("double_bogeys", 0)
            stats.worse_than_double += score_perf.get("worse", 0)

        # Update streak tracking
        is_win = game_result.final_position == 1
        if is_win:
            # Won: increment win streak, reset loss streak
            current_win_streak = int(stats.current_win_streak or 0) + 1
            stats.current_win_streak = current_win_streak
            stats.current_loss_streak = 0
            # Update best win streak if current is higher
            if current_win_streak > int(stats.best_win_streak or 0):
                stats.best_win_streak = current_win_streak
        else:
            # Lost: increment loss streak, reset win streak
            current_loss_streak = int(stats.current_loss_streak or 0) + 1
            stats.current_loss_streak = current_loss_streak
            stats.current_win_streak = 0
            # Update worst loss streak if current is higher
            if current_loss_streak > int(stats.worst_loss_streak or 0):
                stats.worst_loss_streak = current_loss_streak

        # Update role tracking from performance_metrics
        if game_result.performance_metrics:
            role_data = game_result.performance_metrics
            stats.times_as_wolf = int(stats.times_as_wolf or 0) + role_data.get("times_as_wolf", 0)
            stats.times_as_goat = int(stats.times_as_goat or 0) + role_data.get("times_as_goat", 0)
            stats.times_as_pig = int(stats.times_as_pig or 0) + role_data.get("times_as_pig", 0)
            stats.times_as_aardvark = int(stats.times_as_aardvark or 0) + role_data.get("times_as_aardvark", 0)

        # Update performance trends
        performance_point = {
            "game_date": utc_now().isoformat(),
            "earnings": game_result.total_earnings,
            "position": game_result.final_position,
            "holes_won": game_result.holes_won,
            "betting_success": game_result.successful_bets / max(1, game_result.total_bets),
        }

        trends: list[Any] = list(stats.performance_trends) if stats.performance_trends else []
        trends.append(performance_point)

        # Keep only last 50 games for performance
        if len(trends) > 50:
            trends = trends[-50:]

        stats.performance_trends = trends
        stats.last_updated = utc_now().isoformat()

    # Analytics and Insights
    def get_player_performance_analytics(self, player_id: int) -> PlayerPerformanceAnalytics | None:
        """Get comprehensive performance analytics for a player."""
        try:
            profile = self.get_player_profile(player_id)
            stats = self.get_player_statistics(player_id)

            if not profile or not stats:
                return None

            # Legacy wins are stored across every game. The round count is the
            # current season, so that pair is not a win rate.
            from .canonical_round_reads import canonical_mode

            played = stats.games_played or 0
            won = stats.games_won
            same_sample = canonical_mode(self.db) and won is not None and played > 0 and won <= played
            win_rate = (won / played) * 100 if same_sample else None
            avg_position = self._calculate_average_position(player_id)
            recent_form = self._calculate_recent_form(player_id)

            performance_summary = {
                "games_played": stats.games_played,
                "win_rate": None if win_rate is None else round(win_rate, 1),
                "avg_earnings": round(stats.avg_earnings_per_hole, 2)
                if stats.avg_earnings_per_hole is not None
                else None,
                "total_earnings": round(stats.total_earnings, 2),
                "avg_position": round(avg_position, 2) if avg_position is not None else None,
                "recent_form": recent_form,
            }

            # Trend analysis
            trend_analysis = self._analyze_performance_trends(stats.performance_trends or [])

            # Strength analysis
            strength_analysis = {
                "betting": (
                    "Strong"
                    if stats.betting_success_rate is not None and stats.betting_success_rate > 0.6
                    else "Weak"
                    if stats.betting_success_rate is not None and stats.betting_success_rate < 0.4
                    else "Average"
                    if stats.betting_success_rate is not None
                    else "Unavailable"
                ),
                "partnerships": (
                    "Strong"
                    if stats.partnership_success_rate is not None and stats.partnership_success_rate > 0.6
                    else "Weak"
                    if stats.partnership_success_rate is not None and stats.partnership_success_rate < 0.4
                    else "Average"
                    if stats.partnership_success_rate is not None
                    else "Unavailable"
                ),
                "solo_play": (
                    "Unavailable"
                    if stats.solo_wins is None or stats.solo_attempts is None
                    else "Strong"
                    if (stats.solo_wins / max(1, stats.solo_attempts)) > 0.3
                    else "Risky"
                ),
                "consistency": self._calculate_consistency_rating(stats.performance_trends or []),
            }

            # Improvement recommendations
            recommendations = self._generate_improvement_recommendations(stats)

            # Comparative analysis (vs other players)
            comparative_analysis = self._get_comparative_analysis(player_id, stats)

            return PlayerPerformanceAnalytics(
                player_id=player_id,
                player_name=profile.name,
                performance_summary=performance_summary,
                trend_analysis=trend_analysis,
                strength_analysis=strength_analysis,
                improvement_recommendations=recommendations,
                comparative_analysis=comparative_analysis,
            )

        except Exception as e:
            logger.error(f"Error getting performance analytics for player {player_id}: {e}")
            raise

    def get_leaderboard(self, limit: int = 10) -> list[LeaderboardEntry]:
        """Get the player leaderboard (real players only, no AI)."""
        try:
            from .canonical_round_reads import canonical_mode

            canonical = canonical_mode(self.db)
            # Query for active real players with statistics (exclude AI players)
            query = (
                self.db.query(PlayerProfile, PlayerStatistics)
                .join(PlayerStatistics, PlayerProfile.id == PlayerStatistics.player_id)
                .filter(
                    PlayerProfile.is_active == 1,  # Only active players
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

            leaderboard = []
            for rank, (profile, stats) in enumerate(players_with_stats, 1):
                win_percentage = (stats.games_won / max(1, stats.games_played)) * 100
                avg_earnings = stats.avg_earnings_per_hole

                leaderboard.append(
                    LeaderboardEntry(
                        rank=rank,
                        player_id=profile.id,
                        player_name=profile.name,
                        games_played=stats.games_played,
                        known_participation_count=getattr(stats, "known_participation_count", stats.games_played),
                        scored_round_count=stats.games_played,
                        incomplete_round_count=getattr(stats, "incomplete_round_count", 0),
                        win_percentage=round(win_percentage, 1),
                        avg_earnings=round(avg_earnings, 2) if avg_earnings is not None else None,
                        total_earnings=round(stats.total_earnings, 2),
                        partnership_success=round(stats.partnership_success_rate * 100, 1)
                        if stats.partnership_success_rate is not None
                        else None,
                    )
                )

            return leaderboard

        except Exception as e:
            logger.error(f"Error getting leaderboard: {e}")
            raise

    # Helper methods for analytics
    def _result_query(self, *columns):
        from .canonical_round_reads import accepted_rows, canonical_mode

        query = self.db.query(*columns)
        if canonical_mode(self.db):
            rows, _ = accepted_rows(self.db, eligible_only=True, season_only=True)
            from ..models import GameRecord

            query = query.join(GameRecord, GameRecord.id == GamePlayerResult.game_record_id).filter(
                GamePlayerResult.id.in_([r.id for _, r in rows])
            )
        return query.filter(GamePlayerResult.final_position.isnot(None))

    def _calculate_average_position(self, player_id: int) -> float:
        """Calculate average finishing position for a player."""
        from .canonical_round_reads import canonical_mode, profile_statistics

        if canonical_mode(self.db):
            stats = profile_statistics(self.db, player_id).get(player_id)
            positions = [r["position"] for r in stats.performance_trends] if stats else []
            return sum(positions) / len(positions) if positions else None
        results = (
            self._result_query(GamePlayerResult.final_position)
            .filter(GamePlayerResult.player_profile_id == player_id)
            .all()
        )

        if not results:
            return 0.0

        positions = [int(result.final_position) for result in results]
        return float(sum(positions) / len(positions))

    def _calculate_recent_form(self, player_id: int, games: int = 5) -> str:
        """Calculate recent form based on last N games."""
        from .canonical_round_reads import canonical_mode, profile_statistics

        if canonical_mode(self.db):
            stats = profile_statistics(self.db, player_id).get(player_id)
            positions = [r["position"] for r in stats.performance_trends[-games:]] if stats else []
            if not positions:
                return "No recent games"
            average = sum(positions) / len(positions)
            return (
                "Excellent" if average <= 1.5 else "Good" if average <= 2 else "Average" if average <= 2.5 else "Poor"
            )
        results = (
            self._result_query(GamePlayerResult.final_position)
            .filter(GamePlayerResult.player_profile_id == player_id)
            .order_by(desc(GamePlayerResult.created_at))
            .limit(games)
            .all()
        )

        if not results:
            return "No recent games"

        positions = [result.final_position for result in results]
        avg_position = sum(positions) / len(positions)

        if avg_position <= 1.5:
            return "Excellent"
        if avg_position <= 2.0:
            return "Good"
        if avg_position <= 2.5:
            return "Average"
        return "Poor"

    def _analyze_performance_trends(self, trends: list[dict[str, Any]]) -> dict[str, Any]:
        """Analyze performance trends over time."""
        if not trends or len(trends) < 3:
            return {"status": "insufficient_data"}

        recent_trends = trends[-10:] if len(trends) >= 10 else trends

        # Calculate trend direction for earnings
        earnings = [t["earnings"] for t in recent_trends]
        earnings_trend = "improving" if earnings[-1] > earnings[0] else "declining"

        # Calculate trend direction for position (lower is better)
        positions = [t["position"] for t in recent_trends if t["position"] is not None]
        position_trend = ("improving" if positions[-1] < positions[0] else "declining") if positions else "unavailable"

        return {
            "status": "sufficient_data",
            "earnings_trend": earnings_trend,
            "position_trend": position_trend,
            "games_analyzed": len(recent_trends),
            "volatility": self._calculate_volatility(earnings),
        }

    def _calculate_consistency_rating(self, trends: list[dict[str, Any]]) -> str:
        """Calculate consistency rating based on performance variance."""
        if not trends or len(trends) < 5:
            return "Unknown"

        positions = [t["position"] for t in trends if t["position"] is not None]
        if len(positions) < 5:
            return "Unknown"
        variance = sum((p - sum(positions) / len(positions)) ** 2 for p in positions) / len(positions)

        if variance < 0.5:
            return "Very Consistent"
        if variance < 1.0:
            return "Consistent"
        if variance < 2.0:
            return "Moderate"
        return "Inconsistent"

    def _calculate_volatility(self, values: list[float]) -> str:
        """Calculate volatility rating for earnings."""
        if not values or len(values) < 3:
            return "Unknown"

        mean_val = sum(values) / len(values)
        variance = sum((v - mean_val) ** 2 for v in values) / len(values)
        std_dev = variance**0.5

        if std_dev < mean_val * 0.3:
            return "Low"
        if std_dev < mean_val * 0.6:
            return "Medium"
        return "High"

    def _generate_improvement_recommendations(self, stats: PlayerStatisticsResponse) -> list[str]:
        """Generate personalized improvement recommendations."""
        recommendations = []

        # Betting recommendations
        if stats.betting_success_rate is not None and stats.betting_success_rate < 0.4:
            recommendations.append("Focus on conservative betting until you improve your success rate")
        elif stats.betting_success_rate is not None and stats.betting_success_rate > 0.7:
            recommendations.append("You're a strong bettor - consider more aggressive strategies")

        # Partnership recommendations
        if (
            stats.partnership_success_rate is not None
            and stats.partnership_success_rate < 0.4
            and stats.partnerships_formed > 5
        ):
            recommendations.append("Consider being more selective when choosing partners")

        # Solo play recommendations
        solo_success = (
            stats.solo_wins / max(1, stats.solo_attempts)
            if stats.solo_wins is not None and stats.solo_attempts is not None
            else None
        )
        if solo_success is not None and solo_success < 0.2 and stats.solo_attempts > 3:
            recommendations.append("Solo play is risky for you - focus on partnerships")
        elif solo_success is not None and solo_success > 0.4:
            recommendations.append("You excel at solo play - use it strategically")

        # General recommendations
        if stats.games_played < 10:
            recommendations.append("Play more games to establish reliable performance patterns")

        if not recommendations:
            recommendations.append("Keep up the good work! Continue refining your strategy")

        return recommendations

    def _get_comparative_analysis(self, player_id: int, stats: PlayerStatisticsResponse) -> dict[str, Any]:
        """Get comparative analysis against other players."""
        try:
            from .canonical_round_reads import canonical_mode, profile_statistics

            canonical = canonical_mode(self.db)
            # Get average stats for all players
            all_stats = (
                [s for s in profile_statistics(self.db).values() if s.games_played >= 5]
                if canonical
                else self.db.query(PlayerStatistics).filter(PlayerStatistics.games_played >= 5).all()
            )

            if not all_stats:
                return {"status": "insufficient_data"}

            # Calculate percentiles
            earnings_values = sorted([float(s.total_earnings) for s in all_stats])
            win_rates = sorted([float(s.games_won) / max(1, int(s.games_played)) for s in all_stats])

            player_earnings_percentile = self._calculate_percentile(float(stats.total_earnings), earnings_values)
            player_win_rate = float(stats.games_won) / max(1, int(stats.games_played))
            player_win_rate_percentile = self._calculate_percentile(player_win_rate, win_rates)

            return {
                "status": "available",
                "earnings_percentile": round(player_earnings_percentile, 1),
                "win_rate_percentile": round(player_win_rate_percentile, 1),
                "players_compared": len(all_stats),
                "ranking_summary": self._get_ranking_summary(player_earnings_percentile, player_win_rate_percentile),
            }

        except Exception as e:
            logger.error(f"Error in comparative analysis: {e}")
            return {"status": "error"}

    def _calculate_percentile(self, value: float, sorted_values: list[float]) -> float:
        """Calculate percentile rank for a value in a sorted list."""
        if not sorted_values:
            return 0.0

        rank = sum(1 for v in sorted_values if v <= value)
        return (rank / len(sorted_values)) * 100

    def _get_ranking_summary(self, earnings_percentile: float, win_rate_percentile: float) -> str:
        """Generate a ranking summary based on percentiles."""
        avg_percentile = (earnings_percentile + win_rate_percentile) / 2

        if avg_percentile >= 90:
            return "Elite Player"
        if avg_percentile >= 75:
            return "Strong Player"
        if avg_percentile >= 50:
            return "Average Player"
        if avg_percentile >= 25:
            return "Developing Player"
        return "Beginner Player"

    # Achievement System
    def check_and_award_achievements(self, player_id: int, game_result: GamePlayerResultCreate) -> list[str]:
        """Check for new achievements and award them."""
        try:
            awarded_achievements: list[str] = []

            # Get current stats. The public games_won count is the season's
            # quarter leaders. First Victory is the stored in-app counter.
            stats = self.get_player_statistics(player_id)
            stored = self.db.query(PlayerStatistics).filter(PlayerStatistics.player_id == player_id).first()
            if not stats:
                return awarded_achievements

            # Check various achievement conditions
            achievements_to_check = [
                (
                    "first_win",
                    "First Victory",
                    "Won your first game",
                    lambda: stored is not None and int(stored.games_won or 0) == 1,
                ),
                (
                    "big_earner",
                    "Big Earner",
                    "Earned over 20 quarters in a single game",
                    lambda: game_result.total_earnings >= 20,
                ),
                (
                    "partnership_master",
                    "Partnership Master",
                    "Won 10 games with partners",
                    lambda: stats.partnerships_won is not None and stats.partnerships_won >= 10,
                ),
                (
                    "solo_warrior",
                    "Solo Warrior",
                    "Won 5 games going solo",
                    lambda: stats.solo_wins is not None and stats.solo_wins >= 5,
                ),
                (
                    "betting_expert",
                    "Betting Expert",
                    "Achieved 70% betting success rate with 20+ bets",
                    lambda: (
                        stats.betting_success_rate is not None
                        and stats.betting_success_rate >= 0.7
                        and stats.total_bets >= 20
                    ),
                ),
                (
                    "veteran",
                    "Veteran Player",
                    "Played 50 games",
                    lambda: stats.games_played >= 50,
                ),
                (
                    "consistent_winner",
                    "Consistent Winner",
                    "Won 5 games in a row",
                    lambda: self._check_win_streak(player_id, 5),
                ),
            ]

            for achievement_type, name, description, condition in achievements_to_check:
                # Check if already awarded
                existing = (
                    self.db.query(PlayerAchievement)
                    .filter(
                        and_(
                            PlayerAchievement.player_profile_id == player_id,
                            PlayerAchievement.achievement_type == achievement_type,
                        )
                    )
                    .first()
                )

                if not existing and condition():
                    # Award achievement
                    achievement = PlayerAchievement(
                        player_profile_id=player_id,
                        achievement_type=achievement_type,
                        achievement_name=name,
                        description=description,
                        earned_date=utc_now().isoformat(),
                        achievement_data={"game_result": game_result.model_dump()},
                    )

                    self.db.add(achievement)
                    awarded_achievements.append(name)

            if awarded_achievements:
                self.db.commit()
                logger.info(f"Awarded achievements to player {player_id}: {awarded_achievements}")

            return awarded_achievements

        except Exception as e:
            logger.error(f"Error checking achievements for player {player_id}: {e}")
            return []

    def _check_win_streak(self, player_id: int, streak_length: int) -> bool:
        """Check if player has a current win streak of specified length."""
        from .canonical_round_reads import canonical_mode, profile_statistics

        if canonical_mode(self.db):
            stats = profile_statistics(self.db, player_id).get(player_id)
            return stats is not None and stats.current_win_streak >= streak_length
        recent_results = (
            self._result_query(GamePlayerResult.final_position)
            .filter(GamePlayerResult.player_profile_id == player_id)
            .order_by(desc(GamePlayerResult.created_at))
            .limit(streak_length)
            .all()
        )

        if len(recent_results) < streak_length:
            return False

        return all(result.final_position == 1 for result in recent_results)
