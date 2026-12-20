"""In-app commissioner grants on linked player profiles. Admins manage this role."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import PlayerProfile
from ..utils.admin_auth import require_admin
from ..utils.time import utc_now

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin/commissioners", tags=["players"])


def _row(player: PlayerProfile) -> dict[str, Any]:
    return {
        "id": player.id,
        "name": player.name,
        "legacy_name": player.legacy_name,
        "email": player.email,
        "auth0_id": (player.preferences or {}).get("auth0_id"),
        "is_commissioner": bool(player.commissioner_granted),
        "commissioner_granted_by": player.commissioner_granted_by,
        "commissioner_granted_at": player.commissioner_granted_at,
    }


def _get(db: Session, player_id: int) -> PlayerProfile:
    player = db.query(PlayerProfile).filter(PlayerProfile.id == player_id).with_for_update().first()
    if not player:
        raise HTTPException(status_code=404, detail="Player profile not found")
    return player


def _require_grant_eligible(db: Session, player: PlayerProfile) -> None:
    if not player.is_active or not (player.preferences or {}).get("auth0_id"):
        raise HTTPException(
            status_code=400,
            detail="This profile needs to sign in (and be linked) before it can be made a commissioner.",
        )
    auth0_id = player.preferences["auth0_id"]
    shared = db.query(PlayerProfile).filter(PlayerProfile.preferences["auth0_id"].as_string() == auth0_id).count()
    if shared > 1:
        raise HTTPException(
            status_code=400,
            detail="This login matches multiple profiles. Fix it in Account links before making it a commissioner.",
        )


@router.get("", dependencies=[Depends(require_admin)])
def list_commissioners(db: Session = Depends(get_db)) -> dict[str, Any]:
    flagged = (
        db.query(PlayerProfile)
        .filter(PlayerProfile.commissioner_granted == 1, PlayerProfile.is_active == 1)
        .order_by(PlayerProfile.id)
        .all()
    )
    return {"profile_commissioners": [_row(p) for p in flagged]}


@router.post("/{player_id}")
def grant_commissioner(
    player_id: int, actor: dict[str, Any] = Depends(require_admin), db: Session = Depends(get_db)
) -> dict[str, Any]:
    player = _get(db, player_id)
    _require_grant_eligible(db, player)
    if not player.commissioner_granted:
        player.commissioner_granted = 1
        player.commissioner_granted_by = actor.get("email")
        player.commissioner_granted_at = utc_now().isoformat()
        db.commit()
        logger.info("Commissioner granted to profile %s by %s", player.id, actor.get("email"))
    return _row(player)


@router.delete("/{player_id}")
def revoke_commissioner(
    player_id: int, actor: dict[str, Any] = Depends(require_admin), db: Session = Depends(get_db)
) -> dict[str, Any]:
    player = _get(db, player_id)
    if player.commissioner_granted:
        player.commissioner_granted = 0
        player.commissioner_granted_by = None
        player.commissioner_granted_at = None
        db.commit()
        logger.info("Commissioner revoked from profile %s by %s", player.id, actor.get("email"))
    return _row(player)
