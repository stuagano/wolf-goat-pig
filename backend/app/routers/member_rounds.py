"""Honor-system group results and historical peer-attestation endpoints.

One linked participant posts 2-4 player results in one transaction. New results
use status='posted' and count immediately; historical pending records are left
intact and can still be attested through the legacy API.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import GameStateModel, LegacyRound, PlayerProfile
from ..services.auth_service import get_current_user
from ..services.legacy_player_service import get_canonical_name
from ..services.unified_data_service import get_unified_data_service
from ..utils.admin_auth import is_admin_profile
from ..utils.time import utc_now

logger = logging.getLogger(__name__)

router = APIRouter(tags=["member-rounds"])

# Same ceiling as /games/from-scorecard — oversized payloads are ignored, not rejected.
_SCORECARD_IMAGE_MAX_CHARS = 2_000_000


class PlayerRoundResult(BaseModel):
    member: str = Field(..., min_length=1, description="Canonical roster name")
    score: int = Field(..., strict=True, ge=-2147483648, le=2147483647, description="Whole quarters won or lost")


class PostRoundRequest(BaseModel):
    """One participant submits the whole group's results on the honor system."""

    date: str = Field(..., description="Date in YYYY-MM-DD format")
    # Wolf Goat Pig is played in groups of 4, 5, or 6.
    results: list[PlayerRoundResult] = Field(..., min_length=2, max_length=6)
    location: str | None = None
    group: str | None = None
    duration: str | None = None
    # Optional downscaled JPEG data-URL / base64, same pattern as scorecard scans.
    image_base64: str | None = None


def _usable_scorecard_image(image_base64: str | None) -> str | None:
    if not image_base64 or len(image_base64) > _SCORECARD_IMAGE_MAX_CHARS:
        return None
    return image_base64


def _attach_scorecard_image(db: Session, game_id: str | None, image_base64: str | None) -> None:
    """Best-effort: store the photo on the round's GameStateModel when one exists."""
    image = _usable_scorecard_image(image_base64)
    if not game_id or not image:
        return
    game = db.query(GameStateModel).filter_by(game_id=game_id).one_or_none()
    if game is not None:
        game.scorecard_image = image


def _ensure_photo_game(
    db: Session,
    *,
    body: PostRoundRequest,
    results: dict[str, int],
    profile_ids: dict[str, int],
    now: str,
) -> str | None:
    """Legacy writer path has no game row; create one so the optional photo can live there."""
    image = _usable_scorecard_image(body.image_base64)
    if not image:
        return None
    game_id = str(uuid.uuid4())
    players = [
        {"id": f"p{i}", "name": name, "player_profile_id": profile_ids.get(name.lower())}
        for i, name in enumerate(results, 1)
    ]
    standings = {f"p{i}": score for i, (_name, score) in enumerate(results.items(), 1)}
    db.add(
        GameStateModel(
            game_id=game_id,
            game_status="completed",
            state={
                "game_status": "completed",
                "source": "member_post",
                "course_name": body.location,
                "played_at": body.date,
                "player_count": len(players),
                "players": players,
                "standings": standings,
            },
            scorecard_image=image,
            created_at=now,
            updated_at=now,
        )
    )
    return game_id


def _serialize(r: LegacyRound) -> dict[str, Any]:
    """Render a round in the pinned response shape."""
    return {
        "id": r.id,
        "round_code": f"WGP-{r.id}",
        "date": r.date,
        "score": r.score,
        "member": r.member,
        "location": r.location,
        "status": r.status,
        "foursome": r.foursome or [],
        "attested_by": r.attested_by_profile_id,
        "attested_at": r.attested_at.isoformat() if r.attested_at else None,
    }


def _history_from_rounds(
    member: str, rounds: list[Any], *, statistics_rounds=None, recent_limit: int = 5
) -> dict[str, Any]:
    """Aggregate club history for the Account personal-stats panel.

    ``score`` on these rounds is quarters won/lost (not stroke play), matching
    the Google Sheet / legacy_rounds convention.
    """
    if not rounds:
        return {
            "found": False,
            "member": member,
            "rounds_played": 0,
            "known_participation_count": 0,
            "incomplete_round_count": 0,
            "total_quarters": 0,
            "average_per_round": None,
            "best_round": None,
            "worst_round": None,
            "recent_rounds": [],
        }

    statistics_rounds = rounds if statistics_rounds is None else statistics_rounds
    scored = [r for r in statistics_rounds if r.score_eligible and r.score is not None]
    total_quarters = sum(r.score for r in scored)
    round_count = len(scored)
    best = max((r.score for r in scored), default=None)
    worst = min((r.score for r in scored), default=None)
    recent = [
        {
            "date": r.date_sortable,
            "date_display": r.date,
            "score": r.score,
            "location": r.location,
            "group": r.group,
            "source": r.source,
            "game_id": r.game_id,
            "score_eligible": r.score_eligible,
            "detail_coverage": r.detail_coverage,
            "participant_id": r.participant_id,
        }
        for r in rounds[:recent_limit]
    ]

    return {
        "found": True,
        "member": rounds[0].member,
        "rounds_played": round_count,
        "known_participation_count": len(statistics_rounds),
        "incomplete_round_count": len(statistics_rounds) - round_count,
        "total_quarters": total_quarters,
        "average_per_round": round(total_quarters / round_count, 1) if round_count else None,
        "best_round": best,
        "worst_round": worst,
        "recent_rounds": recent,
    }


@router.post("/players/me/round", status_code=201)
def post_my_round(
    body: PostRoundRequest,
    current_user: PlayerProfile = Depends(get_current_user),
    db: Session = Depends(get_db),
    response: Response = None,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    """Post every participant's result atomically, without peer attestation."""
    from ..schemas.round_identity import RoundDraft
    from ..services.round_writes import create_observation, writer_mode

    mode = writer_mode(db)
    is_admin = is_admin_profile(current_user)
    if not current_user.legacy_name and not is_admin:
        raise HTTPException(status_code=400, detail="Link your roster name before posting results")
    try:
        parsed_date = datetime.strptime(body.date, "%Y-%m-%d")
        if parsed_date.strftime("%Y-%m-%d") != body.date:
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")

    results: dict[str, int] = {}
    for result in body.results:
        canonical = get_canonical_name(result.member.strip(), db)
        if not canonical:
            raise HTTPException(status_code=400, detail=f"'{result.member}' is not a valid roster name")
        if canonical in results:
            raise HTTPException(status_code=400, detail="Each player must appear exactly once")
        results[canonical] = result.score
    if not is_admin and (current_user.legacy_name or "").lower() not in {name.lower() for name in results}:
        raise HTTPException(status_code=400, detail="Include your own result when posting for the group")

    existing = (
        db.query(LegacyRound)
        .filter(
            LegacyRound.source == "member",
            func.lower(LegacyRound.member).in_([name.lower() for name in results]),
            LegacyRound.date == body.date,
        )
        .first()
    )
    if existing and mode == "legacy":
        raise HTTPException(status_code=409, detail=f"{existing.member} already has a posted result for that date")

    profiles = (
        db.query(PlayerProfile)
        .filter(func.lower(PlayerProfile.legacy_name).in_([name.lower() for name in results]))
        .all()
    )
    profile_ids = {p.legacy_name.lower(): p.id for p in profiles}
    canonical_result = None
    receipt = None
    if mode == "canonical":
        if len(profile_ids) != len(profiles):
            raise HTTPException(400, "Ambiguous profile mapping; review roster links")
        draft = RoundDraft(
            played_on=parsed_date.date(),
            raw_date=body.date,
            course_name=body.location,
            group=body.group,
            players=[
                {
                    "participant_id": f"p{i}",
                    "name": name,
                    "profile_id": profile_ids.get(name.lower()),
                    "quarters": score,
                }
                for i, (name, score) in enumerate(results.items(), 1)
            ],
            roster_complete=True,
            actor_profile_id=current_user.id,
        )
        receipt, canonical_result = create_observation(
            db, current_user.id, idempotency_key, body.model_dump(mode="json"), draft, "manual"
        )
        if "rounds" in canonical_result:
            if canonical_result["game_id"] is None:
                response.status_code = 202
            return canonical_result
        if canonical_result["game_id"] is None:
            canonical_result["rounds"] = []
            receipt.outcome = canonical_result
            db.commit()
            response.status_code = 202
            return canonical_result
        _attach_scorecard_image(db, canonical_result["game_id"], body.image_base64)
        # Preserve the old index until coordinated cutover. Confirmed distinct
        # same-day games retain their UUID without making competing legacy rows.
        if existing:
            canonical_result["rounds"] = []
            receipt.outcome = canonical_result
            db.commit()
            return canonical_result
    now = utc_now().isoformat()
    linked_game_id = canonical_result["game_id"] if canonical_result else None
    if linked_game_id is None:
        linked_game_id = _ensure_photo_game(db, body=body, results=results, profile_ids=profile_ids, now=now)
    else:
        _attach_scorecard_image(db, linked_game_id, body.image_base64)
    rows = [
        LegacyRound(
            date=body.date,
            group=body.group,
            member=name,
            score=score,
            location=body.location,
            duration=body.duration,
            source="member",
            status="posted",
            synced_at=now,
            created_at=now,
            player_profile_id=profile_ids.get(name.lower()),
            submitted_by_profile_id=current_user.id,
            foursome=[partner for partner in results if partner != name],
            game_id=linked_game_id,
        )
        for name, score in results.items()
    ]
    db.add_all(rows)
    try:
        db.flush()
        result = {"rounds": [_serialize(row) for row in rows]}
        if linked_game_id:
            result["game_id"] = linked_game_id
        if canonical_result:
            result.update(canonical_result)
            receipt.outcome = result
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # A concurrent group submission may win after the preflight check.
        if "ux_member_round_per_day" in str(
            exc.orig
        ) or "UNIQUE constraint failed: legacy_rounds.member, legacy_rounds.date" in str(exc.orig):
            raise HTTPException(
                status_code=409, detail="A result for this group was already posted for that date"
            ) from exc
        raise
    return result


@router.get("/players/me/rounds")
def get_my_rounds(
    current_user: PlayerProfile = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """List results credited to the linked roster player, whoever submitted them."""
    from ..services.canonical_round_reads import canonical_mode

    if canonical_mode(db):
        return [
            {
                "id": r.game_id,
                "round_code": r.game_id,
                "date": r.date_sortable,
                "score": r.score,
                "member": r.member,
                "location": r.location,
                "status": "accepted",
                "foursome": [],
                "attested_by": None,
                "attested_at": None,
                "game_id": r.game_id,
                "participant_id": r.participant_id,
                "score_eligible": r.score_eligible,
                "detail_coverage": r.detail_coverage,
            }
            for r in get_unified_data_service(db).get_profile_history(current_user.id)
        ]
    rows = (
        db.query(LegacyRound)
        .filter(
            LegacyRound.source == "member",
            func.lower(LegacyRound.member) == (current_user.legacy_name or "").lower(),
        )
        .order_by(LegacyRound.date.desc())
        .all()
    )
    return [_serialize(r) for r in rows]


@router.get("/players/me/history")
def get_my_history(
    recent_limit: int = 5,
    current_user: PlayerProfile = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Club history for the signed-in member (sheet + attested + in-app rounds).

    Powers the Account personal-stats panel. Prefer ``legacy_name`` when linked
    so sheet rows match; fall back to display name for accounts that have only
    played in-app games.
    """
    if recent_limit < 1 or recent_limit > 50:
        raise HTTPException(status_code=400, detail="recent_limit must be between 1 and 50")

    lookup_name = (current_user.legacy_name or current_user.name or "").strip()
    if not lookup_name:
        return _history_from_rounds("", [], recent_limit=recent_limit)

    service = get_unified_data_service(db=db)
    from ..services.canonical_round_reads import canonical_mode

    rounds = (
        service.get_profile_history(current_user.id) if canonical_mode(db) else service.get_player_history(lookup_name)
    )
    return _history_from_rounds(lookup_name, rounds, recent_limit=recent_limit)


@router.get("/rounds/pending-attestation")
def get_pending_attestation(
    current_user: PlayerProfile = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """List pending rounds the current member is eligible to attest."""
    if not current_user.legacy_name:
        return []

    rows = (
        db.query(LegacyRound)
        .filter(
            LegacyRound.source == "member",
            LegacyRound.status == "pending",
            LegacyRound.member != current_user.legacy_name,
        )
        .order_by(LegacyRound.date.desc())
        .all()
    )

    legacy = current_user.legacy_name.lower()
    eligible = [r for r in rows if any(n.lower() == legacy for n in (r.foursome or []))]
    return [_serialize(r) for r in eligible]


@router.post("/rounds/{round_id}/attest")
def attest_round(
    round_id: int,
    current_user: PlayerProfile = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Attest a pending round posted by another foursome member."""
    from app.services.round_cutover import guard_writer

    guard_writer(db)
    row = db.query(LegacyRound).filter(LegacyRound.id == round_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Round not found")

    legacy = current_user.legacy_name
    foursome = row.foursome or []
    eligible = bool(legacy) and legacy != row.member and any(n.lower() == legacy.lower() for n in foursome)
    if not eligible:
        raise HTTPException(status_code=403, detail="You are not eligible to attest this round")

    if row.status != "pending":
        raise HTTPException(status_code=409, detail="Round is not pending attestation")

    row.status = "attested"
    row.attested_by_profile_id = current_user.id
    row.attested_at = utc_now()
    db.commit()
    db.refresh(row)

    return _serialize(row)
