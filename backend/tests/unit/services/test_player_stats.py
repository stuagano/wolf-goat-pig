"""Unit tests for the shared player-stats rules (issue #452).

One percentile rule and one recent-form rule live in
app.services.player_stats and are used by both PlayerService and
StatisticsService. These tests cover that shared behaviour with one fixture
set, plus the regression for the 0.0-vs-50.0 empty-peer divergence and the
insights guard that keeps "no peers" from reading as "bottom 25%".
"""

from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, PlayerProfile, PlayerStatistics
from app.services import player_service, statistics_service
from app.services.player_stats import percentile_rank, recent_form_label, recent_form_string

# Test database setup
TEST_DATABASE_URL = "sqlite:///./test_player_stats.db"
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


@pytest.fixture
def new_player(db):
    """A player with stats but fewer than 5 games: no peers qualify for comparison."""
    player = PlayerProfile(
        name="New Player",
        handicap=18.0,
        is_active=1,
        is_ai=0,
        created_at=datetime.now().isoformat(),
    )
    db.add(player)
    db.flush()
    db.add(
        PlayerStatistics(
            player_id=player.id,
            games_played=3,
            games_won=1,
            total_earnings=30.0,
            betting_success_rate=0.3,
            total_bets=60,
            successful_bets=18,
            partnership_success_rate=0.5,
            partnerships_formed=6,
            partnerships_won=3,
            last_updated=datetime.now().isoformat(),
        )
    )
    db.commit()
    return player


class TestPercentileRank:
    """The one percentile rule shared by both services."""

    def test_percentile_with_values(self):
        assert percentile_rank(50, [0, 25, 50, 75, 100]) == 60.0  # 3 values <= 50, 3/5 = 60%

    def test_percentile_empty_is_zero(self):
        """No peers means 0.0, not a claimed median (the 50.0 default is gone)."""
        assert percentile_rank(50, []) == 0.0

    def test_percentile_ties(self):
        assert percentile_rank(2, [1, 2, 2, 3]) == 75.0  # ties count together
        assert percentile_rank(0, [1, 2, 3]) == 0.0  # below every peer
        assert percentile_rank(3, [1, 2, 3]) == 100.0

    def test_both_services_use_the_same_rule(self):
        """Regression: the two private _calculate_percentile helpers are gone."""
        assert player_service.percentile_rank is percentile_rank
        assert statistics_service.percentile_rank is percentile_rank
        assert not hasattr(player_service.PlayerService, "_calculate_percentile")
        assert not hasattr(statistics_service.StatisticsService, "_calculate_percentile")

    def test_advanced_metrics_no_peers_is_zero_not_median(self, db, new_player):
        """Regression: a player with no peers got 50.0 ("median") on every metric."""
        service = statistics_service.StatisticsService(db)
        metrics = service.get_advanced_player_metrics(new_player.id)

        assert metrics  # the player has stats; only the peer lists are empty
        for name, metric in metrics.items():
            assert metric.percentile == 0.0, f"{name} claimed a rank with no peers"


class TestRecentFormLabel:
    """The label renderer (PlayerService's analytics output)."""

    def test_thresholds(self):
        assert recent_form_label([1, 2]) == "Excellent"  # average exactly 1.5
        assert recent_form_label([2, 2]) == "Good"  # average exactly 2.0
        assert recent_form_label([2, 3]) == "Average"  # average exactly 2.5
        assert recent_form_label([4, 4]) == "Poor"

    def test_no_games(self):
        assert recent_form_label([]) == "No recent games"


class TestRecentFormString:
    """The W/2/3/L renderer (StatisticsService's streak-analysis output)."""

    def test_form_string(self):
        assert recent_form_string([1, 1, 2, 3, 4]) == "WW23L"

    def test_empty(self):
        assert recent_form_string([]) == ""


class TestInsightsGuard:
    """No peers must not read as 'bottom 25%' once the empty percentile is 0.0."""

    def test_no_betting_rank_insight_without_peers(self, db, new_player):
        service = statistics_service.StatisticsService(db)
        insights = service.get_player_insights(new_player.id)

        titles = [insight.title for insight in insights]
        assert "Improve Betting Strategy" not in titles
        assert "Excellent Betting Skills" not in titles

    def test_betting_rank_insight_with_peers(self, db, new_player):
        """The guard only bites when the peer list is empty; real ranks still fire."""
        for i in range(6):
            peer = PlayerProfile(
                name=f"Peer {i}",
                handicap=10.0,
                is_active=1,
                is_ai=0,
                created_at=datetime.now().isoformat(),
            )
            db.add(peer)
            db.flush()
            db.add(
                PlayerStatistics(
                    player_id=peer.id,
                    games_played=20,
                    games_won=10,
                    total_earnings=200.0,
                    betting_success_rate=0.9,
                    total_bets=100,
                    successful_bets=90,
                    last_updated=datetime.now().isoformat(),
                )
            )
        db.commit()

        service = statistics_service.StatisticsService(db)
        insights = service.get_player_insights(new_player.id)

        assert "Improve Betting Strategy" in [insight.title for insight in insights]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
