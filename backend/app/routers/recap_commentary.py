"""Commissioner recap commentary: preview, save, and clear."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas.recap_commentary import RecapCommentaryPreview, RecapCommentarySave, RecapCommentarySaved
from ..services import recap_commentary as commentary
from ..services.auth_service import get_current_user
from ..utils.admin_auth import admin_role, is_admin_role, require_commissioner_or_admin

router = APIRouter(prefix="/commissioner/recap", tags=["commissioner"])


def _caller(auth0_user: dict[str, Any], player, db: Session) -> tuple[int, bool]:
    return player.id, is_admin_role(admin_role(db, auth0_user))


def _target_author(caller_id: int, is_admin: bool, requested: int | None) -> int:
    if requested is None or requested == caller_id:
        return caller_id
    if not is_admin:
        raise HTTPException(status_code=403, detail="Commissioners can only edit their own commentary")
    return requested


@router.get("/{week_start}", response_model=RecapCommentaryPreview)
def get_recap_preview(
    week_start: str,
    auth0_user: dict[str, Any] = Depends(require_commissioner_or_admin),
    player=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    caller_id, is_admin = _caller(auth0_user, player, db)
    return commentary.preview(db, week_start, caller_id=caller_id, is_admin=is_admin)


@router.put("/{week_start}", response_model=RecapCommentarySaved)
def save_recap_commentary(
    week_start: str,
    payload: RecapCommentarySave,
    auth0_user: dict[str, Any] = Depends(require_commissioner_or_admin),
    player=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    caller_id, is_admin = _caller(auth0_user, player, db)
    author_id = _target_author(caller_id, is_admin, payload.author_profile_id)
    row = commentary.save_commentary(db, week_start, text=payload.text, author_profile_id=author_id)
    return {
        "week_start": row.week_start,
        "author_profile_id": row.author_profile_id,
        "text": row.body,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


@router.delete("/{week_start}")
def clear_recap_commentary(
    week_start: str,
    author_profile_id: int | None = Query(default=None),
    auth0_user: dict[str, Any] = Depends(require_commissioner_or_admin),
    player=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    caller_id, is_admin = _caller(auth0_user, player, db)
    author_id = _target_author(caller_id, is_admin, author_profile_id)
    commentary.clear_commentary(db, week_start, author_profile_id=author_id)
    return {"week_start": commentary.parse_week_start(week_start), "author_profile_id": author_id, "cleared": True}
