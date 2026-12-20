"""Players who cancelled a day's signup and are not currently signed up."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from .. import models
from ..schemas.signups import RecentlyDroppedPlayer

_PRESENT_STATUSES = frozenset({"signed_up", "played"})


def recently_dropped_for_day(db: Session, date_str: str) -> list[RecentlyDroppedPlayer]:
    """Cancelled players for one date, newest drop first.

    A player is listed only when they have a cancelled signup and no current
    signed_up or played row for that date. Repeat drops collapse to the latest
    drop time. Older cancelled rows without cancelled_at use updated_at.
    """
    rows = db.query(models.DailySignup).filter(models.DailySignup.date == date_str).all()
    present_ids = {row.player_profile_id for row in rows if row.status in _PRESENT_STATUSES}
    latest: dict[Any, RecentlyDroppedPlayer] = {}
    for row in rows:
        if row.status != "cancelled" or row.player_profile_id in present_ids:
            continue
        dropped_at = row.cancelled_at or row.updated_at or ""
        current = latest.get(row.player_profile_id)
        if current is None or dropped_at > current.dropped_at:
            latest[row.player_profile_id] = RecentlyDroppedPlayer(
                player_name=row.player_name,
                dropped_at=dropped_at,
            )
    return sorted(latest.values(), key=lambda item: item.dropped_at, reverse=True)
