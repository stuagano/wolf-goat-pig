"""Admin: put a player on an upcoming day's sign-up sheet.

For players who ask an organizer to sign them up (e.g. by text). The sign-up is
created exactly as the player's own would be — roster name when linked, otherwise
the profile name — with the same duplicate check, confirmation email and
legacy-sync hook. The adding admin is logged. Removing uses the existing cancel
endpoint, which admins may call on any sign-up.
"""

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db
from ..services.legacy_signup_service import get_legacy_signup_service
from ..services.signup_identity import roster_link, signup_display_name
from ..utils.admin_auth import require_admin
from ..utils.time import club_today, utc_now
from .signups import notify_signup_joined

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/signups/admin", tags=["signups"])

# Queue position is a UTC timestamp. Anything before the club kept this sheet,
# or after "now", cannot be a real place in line.
_EARLIEST_SIGNUP_TIME = datetime(2010, 1, 1)
_FUTURE_GRACE = timedelta(seconds=60)


def normalize_signup_time(value: str) -> str:
    """Return a naive-UTC ISO timestamp. Offset-less values are UTC.

    Rejects times in the future and times before 2010-01-01, which are not
    plausible positions on this sheet.
    """
    text = value.strip()
    if "T" not in text and " " not in text:
        raise ValueError("Signup time must be an ISO-8601 datetime.")
    candidate = f"{text[:-1]}+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValueError("Signup time must be an ISO-8601 datetime.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    utc_dt = parsed.astimezone(UTC).replace(tzinfo=None)
    if utc_dt > utc_now() + _FUTURE_GRACE:
        raise ValueError("Signup time cannot be in the future.")
    if utc_dt < _EARLIEST_SIGNUP_TIME:
        raise ValueError("Signup time is too far in the past.")
    return utc_dt.isoformat(timespec="microseconds")


class AdminSignupCreate(BaseModel):
    date: date
    player_profile_id: int = Field(..., gt=0)
    notes: str | None = Field(None, max_length=500)
    signup_time: str | None = Field(
        None,
        description=(
            "ISO-8601 time this player joined the list. UTC when no offset is given. "
            "Omit to stamp the sign-up at the current time."
        ),
    )

    @field_validator("signup_time")
    @classmethod
    def check_signup_time(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_signup_time(value)


class AdminSignupTimeUpdate(BaseModel):
    """Move a sign-up in the day's order, or put a cancelled one back.

    ``signup_time`` is ISO-8601 and UTC when it has no offset. ``reactivate``
    returns a cancelled sign-up to ``signed_up`` and leaves its original
    ``signup_time`` in place unless a new one is sent too.
    """

    signup_time: str | None = Field(
        None,
        description="ISO-8601 queue time. UTC when no offset is given. Omit to keep the current time.",
    )
    reactivate: bool = Field(
        False,
        description="Set a cancelled sign-up back to signed_up without changing its signup_time.",
    )

    @field_validator("signup_time")
    @classmethod
    def check_signup_time(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_signup_time(value)

    @model_validator(mode="after")
    def require_change(self) -> "AdminSignupTimeUpdate":
        if self.signup_time is None and not self.reactivate:
            raise ValueError("Provide a signup_time or set reactivate to true.")
        return self


@router.get("/players", dependencies=[Depends(require_admin)])
def list_signup_players(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Active profiles an admin can add. ``name`` is what the sheet will show."""
    players = db.query(models.PlayerProfile).filter(models.PlayerProfile.is_active == 1).all()
    choices = []
    for player in players:
        display = signup_display_name(player)
        if not display:
            continue
        choices.append({"id": player.id, "name": display, "legacy_name": roster_link(player.legacy_name)})
    choices.sort(key=lambda row: row["name"].casefold())
    return {"players": choices}


@router.post("", response_model=schemas.DailySignupResponse)
def admin_add_signup(
    body: AdminSignupCreate,
    admin: dict[str, Any] = Depends(require_admin),
    db: Session = Depends(get_db),
) -> schemas.DailySignupResponse:
    if body.date < club_today():
        raise HTTPException(status_code=400, detail="Pick today or a future date.")
    player = db.get(models.PlayerProfile, body.player_profile_id)
    display_name = signup_display_name(player) if player is not None and player.is_active else None
    if not display_name:
        raise HTTPException(status_code=400, detail="That player needs a name before they can be signed up.")

    signup_date = body.date.isoformat()
    existing = (
        db.query(models.DailySignup)
        .filter(
            models.DailySignup.date == signup_date,
            models.DailySignup.player_profile_id == player.id,
            models.DailySignup.status != "cancelled",
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="Player already signed up for this date")

    now = utc_now().isoformat()
    stamped = body.signup_time or now
    signup = models.DailySignup(
        date=signup_date,
        player_profile_id=player.id,
        player_name=display_name,
        signup_time=stamped,
        notes=body.notes,
        status="signed_up",
        created_at=stamped,
        updated_at=now,
    )
    db.add(signup)
    db.commit()
    db.refresh(signup)
    logger.info("Admin %s signed up %s (profile %s) for %s", admin.get("email"), display_name, player.id, signup_date)

    if roster_link(player.legacy_name):
        try:
            if get_legacy_signup_service().sync_signup_created(signup):
                signup.legacy_mirrored = 1
                db.commit()
        except Exception:
            logger.exception("Legacy signup sync failed for admin create id=%s", signup.id)
    notify_signup_joined(signup.id, player.email, display_name, signup_date)
    return schemas.DailySignupResponse.model_validate(signup)


def _mirror_reactivated(db: Session, signup: models.DailySignup) -> None:
    """Mirror and announce a restored sign-up the same way a new admin sign-up is."""
    player = db.get(models.PlayerProfile, signup.player_profile_id)
    if player is not None and roster_link(player.legacy_name):
        try:
            if get_legacy_signup_service().sync_signup_created(signup):
                signup.legacy_mirrored = 1
                db.commit()
        except Exception:
            logger.exception("Legacy signup sync failed for admin reactivate id=%s", signup.id)
    notify_signup_joined(
        signup.id,
        player.email if player is not None else None,
        signup.player_name,
        signup.date,
    )


@router.patch("/{signup_id}/signup-time", response_model=schemas.DailySignupResponse)
def admin_set_signup_time(
    signup_id: int,
    body: AdminSignupTimeUpdate,
    admin: dict[str, Any] = Depends(require_admin),
    db: Session = Depends(get_db),
) -> schemas.DailySignupResponse:
    """Change one sign-up's queue time, or reactivate a cancelled sign-up.

    Admins only. Reactivating keeps the original signup_time unless a new
    signup_time is sent as well, and fails when that player already has an
    active sign-up on the same day.
    """
    signup = db.get(models.DailySignup, signup_id)
    if signup is None:
        raise HTTPException(status_code=404, detail="Sign-up not found")

    reactivated = False
    if body.reactivate and signup.status != "signed_up":
        if signup.status != "cancelled":
            raise HTTPException(status_code=400, detail="Only a cancelled sign-up can be reactivated.")
        conflict = (
            db.query(models.DailySignup)
            .filter(
                models.DailySignup.date == signup.date,
                models.DailySignup.player_profile_id == signup.player_profile_id,
                models.DailySignup.status != "cancelled",
                models.DailySignup.id != signup.id,
            )
            .first()
        )
        if conflict:
            raise HTTPException(status_code=400, detail="Player already signed up for this date")
        signup.status = "signed_up"
        signup.cancelled_at = None
        reactivated = True

    if body.signup_time is not None:
        signup.signup_time = body.signup_time
    signup.updated_at = utc_now().isoformat()
    db.commit()
    db.refresh(signup)
    logger.info(
        "Admin %s set signup %s time=%s reactivate=%s",
        admin.get("email"),
        signup.id,
        signup.signup_time,
        reactivated,
    )
    if reactivated:
        _mirror_reactivated(db, signup)
    return schemas.DailySignupResponse.model_validate(signup)
