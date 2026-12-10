"""Current-season totals taken from the same rounds as the profile card.

``player_statistics`` is not the source for rounds played or total quarters.
Callers overlay these totals onto a response and leave the stored row alone.
"""

from typing import Any

from sqlalchemy.orm import Session

from ..models import PlayerProfile, PlayerStatistics
from .canonical_round_reads import canonical_mode
from .player_name_index import profile_id_for_member, profile_ids_by_member
from .round_identity import course_name
from .unified_data_service import get_unified_data_service, is_scored_round


def _foursome_key(row: Any) -> tuple[str, str, str]:
    return (
        getattr(row, "date_sortable", None) or "",
        getattr(row, "group", None) or "",
        course_name(getattr(row, "location", None) or ""),
    )


def games_won_in(player_rounds: list[Any], season_rounds: list[Any]) -> int:
    """Rounds where this score is the most quarters in its foursome. Ties each win."""
    best: dict[tuple[str, str, str], float] = {}
    for row in season_rounds:
        if not is_scored_round(row):
            continue
        key = _foursome_key(row)
        score = float(row.score)
        current = best.get(key)
        if current is None or score > current:
            best[key] = score
    return sum(
        1 for row in player_rounds if _foursome_key(row) in best and float(row.score) == best[_foursome_key(row)]
    )


def scored_round_totals(
    db: Session,
    player_id: int,
    *,
    rounds: list[Any] | None = None,
    canonical: bool | None = None,
) -> dict[str, Any] | None:
    """Rounds count and quarter total for one profile. None when the profile is gone.

    ``rounds`` is the aliased career list when the caller already loaded it.
    """
    player = db.get(PlayerProfile, player_id)
    if player is None:
        return None
    service = get_unified_data_service(db=db)
    if canonical is None:
        canonical = canonical_mode(db)
    elif hasattr(service, "use_canonical"):
        service.use_canonical(canonical)
    lookup = (player.legacy_name or player.name or "").strip()
    if rounds is not None and not canonical:
        season = service._stats_rounds(rounds, canonical=False, already_aliased=True)
        player_rounds = service._rows_for_player(season, lookup, canonical=False) if lookup else []
    elif canonical:
        player_rounds = service.get_profile_history(player_id)
        season = service._stats_rounds()
    else:
        player_rounds = service.get_player_history(lookup) if lookup else []
        season = service._stats_rounds()
    scored = [row for row in player_rounds if is_scored_round(row)]
    # The same season list the history came from, so a recorded alias is a win
    # on the roster name and a second course that day is a different foursome.
    return {
        "games_played": len(scored),
        "scored_round_count": len(scored),
        "total_earnings": float(sum(row.score for row in scored)) if scored else 0.0,
        "known_participation_count": len(player_rounds),
        "incomplete_round_count": len(player_rounds) - len(scored),
        "games_won": games_won_in(scored, season),
    }


def apply_scored_totals(response: Any, totals: dict[str, Any]) -> Any:
    response.games_played = totals["games_played"]
    response.scored_round_count = totals["scored_round_count"]
    response.total_earnings = totals["total_earnings"]
    response.known_participation_count = totals["known_participation_count"]
    response.incomplete_round_count = totals["incomplete_round_count"]
    response.games_won = totals["games_won"]
    return response


def legacy_leaderboard_pairs(db: Session) -> list[tuple[PlayerProfile, Any]]:
    """Active players ranked by the current season, with stored rows only for detail fields."""
    index = profile_ids_by_member(db)
    merged: dict[int, Any] = {}
    for entry in get_unified_data_service(db=db).get_unified_leaderboard():
        profile_id = profile_id_for_member(entry.member, index)
        if profile_id is None:
            continue
        current = merged.get(profile_id)
        if current is None:
            merged[profile_id] = entry
            continue
        current.quarters += entry.quarters
        current.rounds += entry.rounds
    stored = {row.player_id: row for row in db.query(PlayerStatistics).all()}
    pairs = []
    for profile_id, entry in merged.items():
        profile = db.get(PlayerProfile, profile_id)
        if profile is None or profile.is_active != 1 or int(profile.is_ai or 0) != 0:
            continue
        detail = stored.get(profile_id)
        pairs.append((profile, _TotalsView(detail, entry)))
    pairs.sort(key=lambda pair: (-pair[1].total_earnings, pair[0].id))
    return pairs


class _TotalsView:
    """Stored detail plus the unified round count and quarter total."""

    def __init__(self, stored: PlayerStatistics | None, entry: Any):
        self.games_played = entry.rounds
        self.total_earnings = entry.quarters
        self.known_participation_count = entry.known_participation_count or entry.rounds
        self.incomplete_round_count = entry.incomplete_round_count
        # Stored wins cover every historical game. Sheet rounds in this season
        # have no win, so a percentage against entry.rounds would not be real.
        self.games_won = None
        self.avg_earnings_per_hole = stored.avg_earnings_per_hole if stored is not None else None
        self.partnership_success_rate = stored.partnership_success_rate if stored is not None else None
