"""Public player profile page payload.

``game_history`` is the most recent slice (20 unless the caller asks for more).
``history_summary`` is the current season, the same window as the scoreboard.
``season_lines`` is the career card: one row per workbook season plus a career
total. ``championships`` lists the seasons this player led in quarters.
"""

from pydantic import BaseModel, Field


class PublicProfileHole(BaseModel):
    hole: int | None = None
    quarters: float | None = None
    gross_score: float | None = None


class PublicProfileRound(BaseModel):
    date: str | None = None
    location: str | None = None
    group: str | None = None
    score: float | None = None
    duration: str | None = None
    source: str | None = None
    game_id: str | None = None
    participant_id: str | None = None
    score_eligible: bool | None = None
    detail_coverage: str | None = None
    holes: list[PublicProfileHole] | None = None


class PublicProfileHistorySummary(BaseModel):
    """Quarters totals over every round, not the ``game_history`` slice."""

    known_appearances: int
    scored_rounds: int
    incomplete_rounds: int
    total_quarters: float | None = None
    avg_quarters: float | None = None
    rounds_with_hole_detail: int = 0


class PublicProfileBadge(BaseModel):
    id: int
    name: str
    description: str | None = None
    rarity: str | None = None
    category: str | None = None
    emoji: str | None = None
    earned_at: str | None = None
    showcased: bool = False


class SeasonLine(BaseModel):
    """One workbook season, or the career total (``season`` is ``Career``)."""

    season: str
    rounds: int
    quarters: float
    average: float | None = None
    best: float | None = None
    worst: float | None = None
    finish: int | None = None
    field_size: int | None = None
    current: bool = False
    tied: bool = False


class SeasonChampion(BaseModel):
    """A player who led one or more seasons in total quarters."""

    player_id: int | None = None
    name: str
    seasons: list[str]


class PublicProfileStats(BaseModel):
    """Current-season rounds: played, won, and quarters.

    ``solo_wins`` is not here. Sheet and archive rows do not record a wolf-bet
    solo, so the stored counter is not that number. The admin statistics
    response still carries the hole-level field.
    """

    games_played: int = 0
    known_participation_count: int = 0
    incomplete_round_count: int = 0
    games_won: int = 0
    total_earnings: float = 0.0


class PublicProfilePage(BaseModel):
    id: int
    name: str
    handicap: float | None = None
    # Saved GHIN identity. The profile page shows these and refreshes by
    # ghin_id. It does not search GHIN by name when this number is on file.
    ghin_id: str | None = None
    handicap_source: str | None = None
    ghin_last_updated: str | None = None
    description: str | None = None
    avatar_url: str | None = None
    has_avatar_image: bool = False
    last_played: str | None = Field(
        default=None,
        description=(
            "Latest recorded game as YYYY-MM-DD across the archive, the sheet, "
            "and app rounds. Empty when this player has no dated game."
        ),
    )
    created_at: str | None = None
    available_days: list[int] = Field(default_factory=list)
    game_history: list[PublicProfileRound] = Field(default_factory=list)
    history_summary: PublicProfileHistorySummary
    badges: list[PublicProfileBadge] = Field(default_factory=list)
    total_badges: int = 0
    stats: PublicProfileStats
    season_lines: list[SeasonLine] = Field(default_factory=list)
    championships: list[str] = Field(default_factory=list)
