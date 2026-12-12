"""Shared player-stats rules for PlayerService and StatisticsService.

One percentile rule and one recent-form rule live here so the two services
cannot diverge (issue #452). Both services are also reachable through this
module (lazy re-exports below) so every stats route imports from one place.
"""

from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # statically declares the lazy re-exports from __getattr__
    from .player_service import PlayerService
    from .statistics_service import StatisticsService

__all__ = [
    "PlayerService",
    "StatisticsService",
    "percentile_rank",
    "recent_form_label",
    "recent_form_string",
]


def percentile_rank(value: float, values: Iterable[float]) -> float:
    """Percentile of `value` among `values` (0-100).

    An empty peer list returns 0.0: with nothing to compare against, claiming
    any rank (such as the old 50.0 "median") would be invented data.
    """
    values = list(values)
    if not values:
        return 0.0
    rank = sum(1 for v in values if v <= value)
    return (rank / len(values)) * 100


def recent_form_label(positions: Iterable[float]) -> str:
    """Recent-form label from average finishing position (lower is better)."""
    positions = list(positions)
    if not positions:
        return "No recent games"
    average = sum(positions) / len(positions)
    if average <= 1.5:
        return "Excellent"
    if average <= 2.0:
        return "Good"
    if average <= 2.5:
        return "Average"
    return "Poor"


def recent_form_string(positions: Iterable[int]) -> str:
    """Recent-form string from finishing positions: W for a win, 2/3, L for 4th+."""
    return "".join("W" if p == 1 else "2" if p == 2 else "3" if p == 3 else "L" for p in positions)


def __getattr__(name: str):
    # Lazy re-export: the services import the helpers above, so importing the
    # services at module level here would be a circular import.
    if name == "PlayerService":
        from .player_service import PlayerService

        return PlayerService
    if name == "StatisticsService":
        from .statistics_service import StatisticsService

        return StatisticsService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
