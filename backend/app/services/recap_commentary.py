"""Commissioner commentary attached to a weekly recap.

Commentary is keyed by the same Monday week_start the Monday highlights job
uses. Edits lock once any weekly_highlight_sends row exists for that week.
"""

from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models import PlayerProfile, WeeklyHighlightSend, WeeklyRecapCommentary
from ..schemas.recap_commentary import COMMENTARY_MAX_LENGTH
from ..utils.time import utc_now

LOCKED_DETAIL = "This week's recap has already been sent, so commentary can no longer be edited."


def parse_week_start(week_start: str) -> str:
    """Require a Monday YYYY-MM-DD, matching weekly highlight week_start values."""
    try:
        parsed = date.fromisoformat(week_start)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="week_start must be YYYY-MM-DD") from exc
    if parsed.weekday() != 0:
        raise HTTPException(status_code=400, detail="week_start must be a Monday")
    return parsed.isoformat()


def week_end_for(week_start: str) -> str:
    return (date.fromisoformat(week_start) + timedelta(days=7)).isoformat()


def recap_already_sent(db: Session, week_start: str) -> bool:
    return db.query(WeeklyHighlightSend.id).filter(WeeklyHighlightSend.week_start == week_start).first() is not None


def require_unlocked(db: Session, week_start: str) -> None:
    if recap_already_sent(db, week_start):
        raise HTTPException(status_code=409, detail=LOCKED_DETAIL)


def commentary_entries(db: Session, week_start: str, *, caller_id: int | None = None) -> list[dict[str, Any]]:
    """Authors in created_at order, then id, so the recap email is deterministic."""
    rows = (
        db.query(WeeklyRecapCommentary)
        .filter(WeeklyRecapCommentary.week_start == week_start)
        .order_by(WeeklyRecapCommentary.created_at, WeeklyRecapCommentary.id)
        .all()
    )
    names = dict(
        db.query(PlayerProfile.id, PlayerProfile.name).filter(
            PlayerProfile.id.in_({row.author_profile_id for row in rows} or {0})
        )
    )
    return [
        {
            "author_profile_id": row.author_profile_id,
            "author_name": names.get(row.author_profile_id) or "Commissioner",
            "text": row.body or "",
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            "mine": caller_id is not None and row.author_profile_id == caller_id,
        }
        for row in rows
    ]


def email_commentary(db: Session, week_start: str) -> list[dict[str, str]]:
    """Name + text for the Monday recap email. Empty list means omit the section."""
    return [
        {"author": entry["author_name"], "text": entry["text"]}
        for entry in commentary_entries(db, week_start)
        if (entry["text"] or "").strip()
    ]


def preview(db: Session, week_start: str, *, caller_id: int | None, is_admin: bool) -> dict[str, Any]:
    from .weekly_highlights import compute_highlights

    week_start = parse_week_start(week_start)
    week_end = week_end_for(week_start)
    highlights = compute_highlights(db, week_start, week_end)
    entries = commentary_entries(db, week_start, caller_id=caller_id)
    own = next((entry["text"] for entry in entries if entry["mine"]), None)
    return {
        "week_start": week_start,
        "week_end": week_end,
        "highlights": highlights,
        "commentary": entries,
        "locked": recap_already_sent(db, week_start),
        "own_text": own,
        "caller_profile_id": caller_id,
        "is_admin": is_admin,
    }


def _normalize_text(text: str) -> str:
    cleaned = (text or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Commentary text is required")
    if len(cleaned) > COMMENTARY_MAX_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Commentary must be {COMMENTARY_MAX_LENGTH} characters or fewer",
        )
    return cleaned


def save_commentary(
    db: Session,
    week_start: str,
    *,
    text: str,
    author_profile_id: int,
) -> WeeklyRecapCommentary:
    week_start = parse_week_start(week_start)
    require_unlocked(db, week_start)
    body = _normalize_text(text)
    now = utc_now().isoformat()
    row = (
        db.query(WeeklyRecapCommentary)
        .filter(
            WeeklyRecapCommentary.week_start == week_start,
            WeeklyRecapCommentary.author_profile_id == author_profile_id,
        )
        .first()
    )
    if row is None:
        row = WeeklyRecapCommentary(
            week_start=week_start,
            author_profile_id=author_profile_id,
            body=body,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
    else:
        row.body = body
        row.updated_at = now
    db.commit()
    db.refresh(row)
    return row


def clear_commentary(db: Session, week_start: str, *, author_profile_id: int) -> None:
    week_start = parse_week_start(week_start)
    require_unlocked(db, week_start)
    row = (
        db.query(WeeklyRecapCommentary)
        .filter(
            WeeklyRecapCommentary.week_start == week_start,
            WeeklyRecapCommentary.author_profile_id == author_profile_id,
        )
        .first()
    )
    if row is not None:
        db.delete(row)
        db.commit()
