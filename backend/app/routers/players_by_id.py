"""Players router — avatar, public profile and admin CRUD by ``player_id``."""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db
from ..services.player_service import PlayerService
from ..services.unified_data_service import get_unified_data_service, is_scored_round
from ..utils.admin_auth import require_admin
from ..utils.api_helpers import handle_api_errors, require_not_none
from .players_avatar import (
    _avatar_jpeg_for_player,
)

logger = logging.getLogger("app.routers.players")

router = APIRouter(prefix="/players", tags=["players"])

# Existing callers receive this many most-recent rounds unless they ask for more.
DEFAULT_PUBLIC_HISTORY_LIMIT = 20


def _history_summary(rounds: list[Any]) -> dict[str, Any]:
    """Quarters totals over every scored round, independent of the returned slice."""
    scored = [round_result for round_result in rounds if is_scored_round(round_result)]
    total = sum(round_result.score for round_result in scored) if scored else None
    return {
        "known_appearances": len(rounds),
        "scored_rounds": len(scored),
        "incomplete_rounds": len(rounds) - len(scored),
        "total_quarters": total,
        "avg_quarters": (total / len(scored)) if total is not None else None,
        "rounds_with_hole_detail": sum(1 for round_result in rounds if round_result.hole_scores),
    }


def _public_round(round_result: Any) -> dict[str, Any]:
    return {
        "date": round_result.date_sortable,
        "location": round_result.location,
        "group": round_result.group,
        "score": round_result.score,
        "duration": round_result.duration,
        "source": round_result.source,
        "game_id": round_result.game_id,
        "participant_id": round_result.participant_id,
        "score_eligible": round_result.score_eligible,
        "detail_coverage": round_result.detail_coverage,
        # Only ever present for rounds scored live in the app or via
        # scorecard scan — legacy sheet rounds are a total only.
        "holes": (
            [
                {"hole": hole.get("hole"), "quarters": hole.get("quarters"), "gross_score": hole.get("gross_score")}
                for hole in sorted(round_result.hole_scores, key=lambda hole: hole.get("hole") or 0)
            ]
            if round_result.hole_scores
            else None
        ),
    }


def _recent_rounds(rounds: list[Any], limit: int) -> list[Any]:
    """Most recent first. ``limit`` of 0 keeps the full record."""
    ordered = sorted(rounds, key=lambda round_result: round_result.date_sortable or "", reverse=True)
    if limit <= 0:
        return ordered
    return ordered[:limit]


def _career_for_request(service: Any, canonical: bool) -> tuple[list[Any] | None, list[Any] | None]:
    """One raw career list and one aliased copy.

    ``(None, None)`` when this service cannot list rounds, so a test double that
    only stubs history keeps that path.
    """
    from ..services.season_card import career_source_rounds

    if hasattr(service, "use_canonical"):
        service.use_canonical(canonical)
    loaded = career_source_rounds(service, canonical=canonical)
    if not isinstance(loaded, list):
        return None, None
    aliased = service.display_rounds(loaded)
    return loaded, aliased if isinstance(aliased, list) else loaded


# ============================================================================
# Player Profile CRUD by ID (parameterized - must be after static paths)
# ============================================================================


@router.get("/{player_id}/avatar")
@handle_api_errors(operation_name="get player avatar")
def get_player_avatar(player_id: int, db: Session = Depends(get_db)) -> Response:
    """Serve a player's uploaded avatar image. Public — used directly as an <img> src."""
    player = db.query(models.PlayerProfile).filter(models.PlayerProfile.id == player_id).first()
    if not player:
        raise HTTPException(status_code=404, detail="No uploaded avatar for this player")
    image_bytes = _avatar_jpeg_for_player(player)
    if not image_bytes:
        raise HTTPException(status_code=404, detail="No uploaded avatar for this player")
    return Response(content=image_bytes, media_type="image/jpeg")


@router.get("/{player_id}/public-profile", response_model=schemas.PublicProfilePage)
@handle_api_errors(operation_name="get public player profile")
def get_public_player_profile(
    player_id: int,
    history_limit: Annotated[
        int,
        Query(
            ge=0,
            description=(
                "How many most-recent rounds to include in game_history. "
                "Defaults to 20. Pass 0 to include every round. "
                "history_summary always covers the full record."
            ),
        ),
    ] = DEFAULT_PUBLIC_HISTORY_LIMIT,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Public profile — no auth required.

    Name, handicap, the saved GHIN number, its source, and the last sync time.
    Venmo stays on the authenticated member-contacts list. The page shows the
    stored handicap instead of searching GHIN by name. ``last_played`` is the
    latest dated game across the archive, the sheet, and app rounds.
    ``history_summary`` is the current season; ``game_history`` is the most
    recent slice unless ``history_limit`` asks for more. ``season_lines`` is
    every season plus a career total.
    """
    player = db.query(models.PlayerProfile).filter(models.PlayerProfile.id == player_id).first()
    if not player:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="Player not found")

    # Availability days (which days, no times)
    availability_rows = (
        db.query(models.PlayerAvailability).filter(models.PlayerAvailability.player_profile_id == player_id).all()
    )
    available_days = [a.day_of_week for a in availability_rows if a.is_available]

    from ..services.canonical_round_reads import canonical_mode

    service = get_unified_data_service(db=db)
    canonical = canonical_mode(db)
    raw, shown = _career_for_request(service, canonical)

    # Stats share the aliased list when this request already loaded it.
    stats = PlayerService(db).get_player_statistics(player_id, rounds=shown, canonical=canonical)

    # Badges — showcased (equipped) ones first, in their chosen order, then
    # the rest by most-recently-earned.
    badge_rows = (
        db.query(models.PlayerBadgeEarned, models.Badge)
        .join(models.Badge, models.PlayerBadgeEarned.badge_id == models.Badge.id)
        .filter(models.PlayerBadgeEarned.player_profile_id == player_id)
        .order_by(
            models.PlayerBadgeEarned.showcase_position.is_(None),
            models.PlayerBadgeEarned.showcase_position,
            models.PlayerBadgeEarned.earned_at.desc(),
        )
        .limit(12)
        .all()
    )
    badges = [
        {
            "id": pbe.id,
            "name": b.name,
            "description": b.description,
            "rarity": b.rarity,
            "category": b.category,
            "emoji": b.emoji,
            "earned_at": pbe.earned_at,
            "showcased": pbe.showcase_position is not None,
        }
        for pbe, b in badge_rows
    ]
    total_badges = db.query(models.Badge).count()

    # Game history — actual played/scored rounds (sheet-synced + in-app).
    # The summary covers every round. The list is the recent slice so the
    # default payload stays the size existing callers already receive.
    rounds: list[Any] = []
    season_lines: list[Any] = []
    championships: list[str] = []
    # The stored column only moves when an in-app game is saved, so sheet
    # and archive players look like they never played.
    last_played = None
    if player.legacy_name or player.name:
        from ..services.season_card import latest_played_on

        name = player.legacy_name or player.name
        if shown is None:
            rounds = service.get_profile_history(player_id) if canonical else service.get_player_history(name)
            card = service.player_season_card(name, player_id, match_name=not canonical)
            last_played = latest_played_on(service, name or "", player_id, match_name=not canonical)
        else:
            rounds = service.history_from(
                shown,
                name,
                player_id,
                canonical=canonical,
                match_name=not canonical,
            )
            card = service.player_season_card(
                name,
                player_id,
                match_name=not canonical,
                raw=raw,
                shown=shown,
                canonical=canonical,
            )
            last_played = latest_played_on(service, name or "", player_id, match_name=not canonical, rounds=shown)
        if isinstance(card, dict):
            season_lines = card.get("season_lines") or []
            championships = card.get("championships") or []
    history_summary = _history_summary(rounds)
    game_history = [_public_round(round_result) for round_result in _recent_rounds(rounds, history_limit)]

    return {
        "id": player.id,
        "name": player.name,
        "handicap": player.handicap,
        "ghin_id": player.ghin_id,
        "handicap_source": player.handicap_source,
        "ghin_last_updated": player.ghin_last_updated,
        "description": player.description,
        "avatar_url": player.avatar_url,
        "has_avatar_image": bool(player.has_avatar_image),
        "last_played": last_played,
        "created_at": player.created_at,
        "available_days": available_days,
        "game_history": game_history,
        "history_summary": history_summary,
        "badges": badges,
        "total_badges": total_badges,
        "season_lines": season_lines,
        "championships": championships,
        "stats": {
            "games_played": stats.games_played if stats else 0,
            "known_participation_count": stats.known_participation_count if stats else 0,
            "incomplete_round_count": stats.incomplete_round_count if stats else 0,
            "games_won": stats.games_won if stats and stats.games_won is not None else 0,
            "total_earnings": stats.total_earnings if stats else 0.0,
        },
    }


@router.get("/{player_id}", response_model=schemas.PlayerProfileResponse, dependencies=[Depends(require_admin)])
@handle_api_errors(operation_name="get player profile")
def get_player_profile(player_id: int, db: Session = Depends(get_db)) -> schemas.PlayerProfileResponse:
    """Get a specific player profile."""
    player_service = PlayerService(db)
    profile = player_service.get_player_profile(player_id)
    return require_not_none(profile, "Player", player_id)


@router.put("/{player_id}", response_model=schemas.PlayerProfileResponse, dependencies=[Depends(require_admin)])
@handle_api_errors(operation_name="update player profile")
def update_player_profile(
    player_id: int,
    profile_update: schemas.PlayerProfileUpdate,
    db: Session = Depends(get_db),
) -> schemas.PlayerProfileResponse:
    """Update a player profile."""
    player_service = PlayerService(db)
    updated_profile = player_service.update_player_profile(player_id, profile_update)
    result = require_not_none(updated_profile, "Player", player_id)
    logger.info(f"Updated player profile {player_id}")
    return result


@router.delete("/{player_id}", dependencies=[Depends(require_admin)])
@handle_api_errors(operation_name="delete player profile")
def delete_player_profile(player_id: int, db: Session = Depends(get_db)) -> dict[str, str]:
    """Delete (deactivate) a player profile."""
    player_service = PlayerService(db)
    success = player_service.delete_player_profile(player_id)
    if not success:
        require_not_none(None, "Player", player_id)  # Raises 404
    logger.info(f"Deleted player profile {player_id}")
    return {"message": f"Player {player_id} has been deleted"}
