"""
Signups Router

Legacy player lookup and daily sign-up management.
"""

import logging
import threading
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from .. import database, models, schemas
from ..observability.report import report_exception, report_message
from ..services.auth_service import get_current_user
from ..services.legacy_player_service import (
    add_legacy_player,
    dismiss_pending_player,
    get_legacy_players,
    list_pending_players,
    promote_pending_player,
    validate_player_for_legacy,
)
from ..services.legacy_signup_service import get_legacy_signup_service
from ..services.recently_dropped import recently_dropped_for_day
from ..services.same_day_signup_service import send_same_day_signup_notifications
from ..services.signup_identity import roster_link, signup_display_name
from ..utils.admin_auth import is_admin_profile, require_admin
from ..utils.time import utc_now

logger = logging.getLogger("app.routers.signups")

router = APIRouter(tags=["signups"])


def _deliver_signup_confirmation(signup_id: int, to_email: str, player_name: str, signup_date: str) -> None:
    """Send one signup confirmation email and record the outcome. Best-effort.

    Runs on a daemon thread (own DB session) so the external send never adds
    latency to or breaks POST /signups. Idempotent: re-checks
    ``confirmation_email_sent_at`` under a fresh read and stamps it only after
    the provider accepts, so retried/duplicate signups never double-send (#317).
    Honors the recipient's ``signup_confirmations_enabled`` preference. A soft
    failure (provider returns False) is logged and reported to Sentry rather
    than silently reported as delivered. The row lock serializes overlapping
    deliveries for one signup (e.g. cancel + rejoin mid-send) on PostgreSQL.
    """
    if not to_email:
        return
    db = database.SessionLocal()
    try:
        signup = db.query(models.DailySignup).filter(models.DailySignup.id == signup_id).with_for_update().first()
        if signup is None or signup.confirmation_email_sent_at:
            return  # already sent, or the row vanished — never double-send

        prefs = (
            db.query(models.EmailPreferences)
            .filter(models.EmailPreferences.player_profile_id == signup.player_profile_id)
            .first()
        )
        if prefs is not None and not prefs.signup_confirmations_enabled:
            logger.info("Signup confirmation suppressed by preference for player %s", signup.player_profile_id)
            return

        from ..services.email_service import get_email_service

        svc = get_email_service()
        if not svc.is_configured():
            logger.warning("Signup confirmation skipped for <%s>: email provider not configured", to_email)
            report_message(f"Signup confirmation skipped: provider not configured (signup_id={signup_id})")
            return

        accepted = svc.send_signup_confirmation(to_email, player_name, signup_date)
        if accepted:
            signup.confirmation_email_sent_at = utc_now().isoformat()
            db.commit()
            logger.info("Signup confirmation accepted by provider for signup %s <%s>", signup_id, to_email)
        else:
            logger.error("Signup confirmation rejected by provider for signup %s <%s>", signup_id, to_email)
            report_message(f"Signup confirmation rejected by provider (signup_id={signup_id})")
    except Exception as exc:  # never surface to the signup path
        logger.warning("Failed to send signup confirmation for signup %s: %s", signup_id, exc)
        report_exception(exc)
        db.rollback()
    finally:
        db.close()


def _send_signup_confirmation(signup_id: int, to_email: str | None, player_name: str, signup_date: str) -> None:
    """Dispatch the signup confirmation on a daemon thread (non-blocking)."""
    if not to_email:
        return
    threading.Thread(
        target=_deliver_signup_confirmation,
        args=(signup_id, to_email, player_name, signup_date),
        daemon=True,
        name="signup-confirmation",
    ).start()


def notify_signup_joined(signup_id: int, to_email: str | None, player_name: str, signup_date: str) -> None:
    """Side effects of a player joining a day. Every join path calls this.

    Both sends are idempotent: the confirmation is stamped once
    (``confirmation_email_sent_at``) and same-day alerts record recipients.
    """
    _send_signup_confirmation(signup_id, to_email, player_name, signup_date)
    send_same_day_signup_notifications(signup_id)


def _day_signups(db, date_str: str) -> list[models.DailySignup]:
    """Active signups for one day, in signup order."""
    return (
        db.query(models.DailySignup)
        .filter(models.DailySignup.date == date_str, models.DailySignup.status != "cancelled")
        .order_by(models.DailySignup.signup_time, models.DailySignup.id)
        .all()
    )


@router.get("/legacy-players")
def list_legacy_players():
    """Get all players known to the legacy tee sheet system.

    These are the only player names that will sync successfully
    to the thousand-cranes.com tee sheet.
    """
    players = get_legacy_players()
    return {"count": len(players), "players": players}


@router.get("/legacy-players/validate/{name}")
def validate_legacy_player(name: str):
    """Validate a player name against the legacy system.

    Returns whether the name is valid, the canonical spelling if found,
    and suggestions for similar names if not found.
    """
    return validate_player_for_legacy(name)


@router.get("/legacy-players/search")
def search_legacy_players(q: str = Query(description="Search query for player name")):
    """Search for legacy players by partial name match.

    Returns players whose names contain the search query (case-insensitive).
    """
    players = get_legacy_players()
    query_lower = q.lower()
    matches = [p for p in players if query_lower in p.lower()]
    return {"query": q, "count": len(matches), "players": matches}


# ── Admin: canonical roster + pending-capture management ─────────────────────


class AddLegacyPlayerRequest(BaseModel):
    name: str


class PromotePendingRequest(BaseModel):
    name: str | None = None


@router.post("/legacy-players", dependencies=[Depends(require_admin)])
def admin_add_legacy_player(
    body: AddLegacyPlayerRequest,
):
    """Add a name to the canonical roster (admin only).

    Use once the player is known to exist on the legacy tee-sheet dropdown.
    """
    result = add_legacy_player(body.name, source="admin")
    if result.get("invalid"):
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@router.get("/legacy-players/pending", dependencies=[Depends(require_admin)])
def admin_list_pending_players(
    status: str = Query("pending", description="pending | promoted | dismissed"),
):
    """List golfers captured at sign-up who have no canonical match yet (admin only)."""
    players = list_pending_players(status=status)
    return {"count": len(players), "status": status, "players": players}


@router.post("/legacy-players/pending/{pending_id}/promote", dependencies=[Depends(require_admin)])
def admin_promote_pending_player(
    pending_id: int,
    payload: PromotePendingRequest | None = None,
    db=Depends(database.get_db),
):
    """Promote a pending capture into the canonical roster (admin only).

    Call this once the player has been added to Jeff's legacy dropdown.
    Send ``name`` when the capture is an email or needs correcting.
    """
    result = promote_pending_player(pending_id, db=db, name=payload.name if payload else None)
    if not result.get("promoted"):
        status = 400 if result.get("invalid") else 404
        raise HTTPException(status_code=status, detail=result.get("message", "Cannot promote"))
    return result


@router.post("/legacy-players/pending/{pending_id}/dismiss", dependencies=[Depends(require_admin)])
def admin_dismiss_pending_player(
    pending_id: int,
):
    """Dismiss a pending capture, e.g. a misspelling of an existing player (admin only)."""
    result = dismiss_pending_player(pending_id)
    if not result.get("dismissed"):
        raise HTTPException(status_code=404, detail=result.get("message", "Cannot dismiss"))
    return result


@router.get("/signups/weekly", response_model=schemas.WeeklySignupView)
def get_weekly_signups(week_start: str = Query(description="YYYY-MM-DD format for Monday of the week")):  # type: ignore
    """Get sign-ups for a rolling 7-day period starting from specified Monday."""
    try:
        db = database.SessionLocal()

        # Parse the week start date
        start_date = datetime.strptime(week_start, "%Y-%m-%d")

        # Get all 7 days
        daily_summaries = []
        for i in range(7):
            current_date = start_date + timedelta(days=i)
            date_str = current_date.strftime("%Y-%m-%d")

            signups = _day_signups(db, date_str)

            daily_summaries.append(
                schemas.DailySignupSummary(
                    date=date_str,
                    signups=[schemas.DailySignupResponse.from_orm(signup) for signup in signups],
                    total_count=len(signups),
                )
            )

        return schemas.WeeklySignupView(week_start=week_start, daily_summaries=daily_summaries)

    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Invalid date format: {e!s}")
    except Exception as e:
        logger.error(f"Error getting weekly signups: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get weekly signups: {e!s}")
    finally:
        db.close()


@router.get("/signups")
def get_signups(limit: int = Query(50, description="Maximum number of signups to return")):  # type: ignore
    """Get recent signups with basic information"""
    try:
        db = database.SessionLocal()

        # Get recent signups
        signups = (
            db.query(models.DailySignup)
            .filter(models.DailySignup.status != "cancelled")
            .order_by(models.DailySignup.created_at.desc())
            .limit(limit)
            .all()
        )

        return {
            "signups": [
                {
                    "id": signup.id,
                    "date": signup.date,
                    "player_name": signup.player_name,
                    "player_profile_id": signup.player_profile_id,
                    "status": signup.status,
                    "signup_time": signup.signup_time,
                    "preferred_start_time": signup.preferred_start_time,
                    "notes": signup.notes,
                    "created_at": signup.created_at if signup.created_at else None,
                }
                for signup in signups
            ],
            "total": len(signups),
        }

    except Exception as e:
        logger.error(f"Error getting signups: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get signups: {e!s}")
    finally:
        db.close()


class SignupPreviewResponse(BaseModel):
    """What a dry-run signup would write, without writing it (issue #323)."""

    success: bool = True
    live_write: bool = False
    dry_run: bool = True
    reason: str
    would_sign_up: dict[str, str]
    legacy_sync: str = "skipped"


@router.post(
    "/signups",
    response_model=schemas.DailySignupResponse | SignupPreviewResponse,
    response_model_exclude_unset=True,
)
def create_signup(
    signup: schemas.DailySignupCreate,
    current_user: models.PlayerProfile = Depends(get_current_user),
):  # type: ignore
    """Create a daily sign-up for the authenticated player."""
    try:
        db = database.SessionLocal()
        # Roster link when the player has one (history and the old sheet).
        # Otherwise the profile name — new members are not on the old roster.
        player_name = signup_display_name(current_user)
        if not player_name:
            raise HTTPException(
                status_code=400,
                detail="Add your name in Account before signing up",
            )

        # Check if player already signed up for this date
        existing = (
            db.query(models.DailySignup)
            .filter(
                models.DailySignup.date == signup.date,
                models.DailySignup.player_profile_id == current_user.id,
                models.DailySignup.status != "cancelled",
            )
            .first()
        )

        if existing:
            raise HTTPException(status_code=400, detail="Player already signed up for this date")

        # Preview/testing must not silently mutate the live club tee sheet
        # (issue #323). An explicit dry-run returns the exact name and date and
        # writes nothing — not even our own table.
        legacy_service = get_legacy_signup_service()
        if signup.dry_run:
            logger.info(
                "Daily signup PREVIEW (dry_run requested): would sign up %s for %s",
                player_name,
                signup.date,
            )
            return {
                "success": True,
                "live_write": False,
                "dry_run": True,
                "reason": "dry_run requested",
                "would_sign_up": {"name": player_name, "date": signup.date},
                "legacy_sync": "skipped",
            }

        # Create new signup
        db_signup = models.DailySignup(
            date=signup.date,
            player_profile_id=current_user.id,
            player_name=player_name,
            signup_time=utc_now().isoformat(),
            preferred_start_time=signup.preferred_start_time,
            notes=signup.notes,
            status="signed_up",
            created_at=utc_now().isoformat(),
            updated_at=utc_now().isoformat(),
        )

        db.add(db_signup)
        db.commit()
        db.refresh(db_signup)

        logger.info(f"Created signup for player {player_name} on {signup.date}")

        # Mirror the signup to the legacy CGI sheet when configured.
        # A failed mirror must stay visible — the app signup succeeded, but
        # saying so without saying the live sheet did not is how testers got
        # surprised (issue #323).
        legacy_sync = "skipped"
        # The old CGI sheet only accepts names from its roster. Skip the mirror
        # for players who have no link so a new member is not shown a failed
        # live-sheet write after a successful app signup.
        if roster_link(getattr(current_user, "legacy_name", None)) and legacy_service.live_writes_allowed():
            try:
                mirrored = legacy_service.sync_signup_created(db_signup)
            except Exception:
                logger.exception("Legacy signup sync failed for create id=%s", db_signup.id)
                report_exception()
                mirrored = False
            legacy_sync = "mirrored" if mirrored else "failed"
            if legacy_sync == "failed":
                logger.error(
                    "Live tee-sheet mirror FAILED for %s on %s (signup id=%s)",
                    player_name,
                    signup.date,
                    db_signup.id,
                )
            elif mirrored:
                db_signup.legacy_mirrored = 1
                db.commit()
        else:
            logger.info(
                "Live tee-sheet mirror skipped for %s on %s (signup id=%s): writes disabled",
                player_name,
                signup.date,
                db_signup.id,
            )

        # Confirmation goes to the AUTHENTICATED player's address (never
        # client-supplied), plus same-day alerts to opted-in players.
        notify_signup_joined(db_signup.id, getattr(current_user, "email", None), player_name, signup.date)

        return schemas.DailySignupResponse.from_orm(db_signup).model_copy(update={"legacy_sync": legacy_sync})

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Error creating signup: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create signup: {e!s}")
    finally:
        db.close()


def _require_owner_or_admin(db_signup: models.DailySignup, current_user: models.PlayerProfile) -> None:
    """Only the player who owns a sign-up, or an admin, may change it."""
    if db_signup.player_profile_id != current_user.id and not is_admin_profile(current_user):
        raise HTTPException(status_code=403, detail="You can only change your own sign-up.")


@router.put("/signups/{signup_id}", response_model=schemas.DailySignupResponse)
def update_signup(
    signup_id: int,
    signup_update: schemas.DailySignupUpdate,
    current_user: models.PlayerProfile = Depends(get_current_user),
):  # type: ignore
    """Update a daily sign-up (owner or admin)."""
    try:
        db = database.SessionLocal()

        db_signup = db.query(models.DailySignup).filter(models.DailySignup.id == signup_id).first()
        if not db_signup:
            raise HTTPException(status_code=404, detail="Sign-up not found")
        _require_owner_or_admin(db_signup, current_user)

        joined_day = signup_update.status == "signed_up" and db_signup.status != "signed_up"
        if joined_day:
            db_signup.signup_time = utc_now().isoformat()

        # Update fields
        if signup_update.preferred_start_time is not None:
            db_signup.preferred_start_time = signup_update.preferred_start_time  # type: ignore
        if signup_update.notes is not None:
            db_signup.notes = signup_update.notes  # type: ignore
        now = utc_now().isoformat()
        if signup_update.status is not None:
            if signup_update.status == "cancelled" and db_signup.status != "cancelled":
                db_signup.cancelled_at = now  # type: ignore
            elif signup_update.status != "cancelled":
                db_signup.cancelled_at = None  # type: ignore
            db_signup.status = signup_update.status  # type: ignore

        db_signup.updated_at = now  # type: ignore

        db.commit()
        db.refresh(db_signup)

        logger.info(f"Updated signup {signup_id}")

        owner = db.get(models.PlayerProfile, db_signup.player_profile_id) if db_signup.player_profile_id else None
        if db_signup.legacy_mirrored or (owner and roster_link(owner.legacy_name)):
            try:
                legacy_service = get_legacy_signup_service()
                legacy_service.sync_signup_updated(db_signup)
            except Exception:
                logger.exception("Legacy signup sync failed for update id=%s", db_signup.id)

        if joined_day:
            notify_signup_joined(db_signup.id, owner.email if owner else None, db_signup.player_name, db_signup.date)

        return schemas.DailySignupResponse.from_orm(db_signup)

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Error updating signup {signup_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to update signup: {e!s}")
    finally:
        db.close()


@router.delete("/signups/{signup_id}")
def cancel_signup(
    signup_id: int,
    current_user: models.PlayerProfile = Depends(get_current_user),
):  # type: ignore
    """Cancel a daily sign-up (owner or admin)."""
    try:
        db = database.SessionLocal()

        db_signup = db.query(models.DailySignup).filter(models.DailySignup.id == signup_id).first()
        if not db_signup:
            raise HTTPException(status_code=404, detail="Sign-up not found")
        _require_owner_or_admin(db_signup, current_user)

        now = utc_now().isoformat()
        db_signup.status = "cancelled"  # type: ignore
        db_signup.cancelled_at = now  # type: ignore
        db_signup.updated_at = now  # type: ignore

        db.commit()

        logger.info(f"Cancelled signup {signup_id}")

        legacy_service = get_legacy_signup_service()
        legacy_sync = "skipped"
        # Follow the signup's own mirror flag. The owner may have cleared
        # legacy_name after the old sheet already had this row.
        if db_signup.legacy_mirrored and legacy_service.live_writes_allowed():
            try:
                mirrored = legacy_service.sync_signup_cancelled(db_signup)
            except Exception:
                logger.exception("Legacy signup sync failed for cancel id=%s", db_signup.id)
                report_exception()
                mirrored = False
            legacy_sync = "mirrored" if mirrored else "failed"
            if legacy_sync == "failed":
                logger.error("Live tee-sheet cancel mirror FAILED for signup id=%s", signup_id)
        return {
            "message": "Sign-up cancelled successfully",
            "live_write": legacy_sync == "mirrored",
            "legacy_sync": legacy_sync,
            "name": db_signup.player_name,
            "date": db_signup.date,
        }

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Error cancelling signup {signup_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to cancel signup: {e!s}")
    finally:
        db.close()


@router.post("/signups/{signup_id}/replicate-legacy", dependencies=[Depends(require_admin)])
def replicate_signup_to_legacy(signup_id: int):  # type: ignore
    """Manually replicate a signup to the legacy CGI tee sheet for testing."""
    try:
        db = database.SessionLocal()

        db_signup = db.query(models.DailySignup).filter(models.DailySignup.id == signup_id).first()
        if not db_signup:
            raise HTTPException(status_code=404, detail="Sign-up not found")

        owner = db.get(models.PlayerProfile, db_signup.player_profile_id) if db_signup.player_profile_id else None
        if not owner or not roster_link(owner.legacy_name):
            return {
                "message": "No club roster name is linked, so the old tee sheet was left unchanged.",
                "success": False,
            }

        legacy_service = get_legacy_signup_service()
        success = legacy_service.sync_signup_created(db_signup)

        if success:
            return {"message": "Successfully replicated to legacy signup page", "success": True}
        config = legacy_service.config
        if not config.enabled:
            return {
                "message": "Legacy sync is not enabled. Set LEGACY_SIGNUP_SYNC_ENABLED=true in environment.",
                "success": False,
            }
        if not config.create_url:
            return {
                "message": "No legacy URL configured. Set LEGACY_SIGNUP_CREATE_URL in environment.",
                "success": False,
            }
        return {
            "message": "Legacy replication attempted but was not successful. Check server logs.",
            "success": False,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error replicating signup {signup_id} to legacy: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to replicate to legacy: {e!s}")
    finally:
        db.close()


@router.get("/signups/weekly-with-messages", response_model=schemas.WeeklySignupWithMessagesView)
def get_weekly_signups_with_messages(week_start: str = Query(description="YYYY-MM-DD format for Monday of the week")):  # type: ignore
    """Get sign-ups and messages for a rolling 7-day period starting from specified Monday."""
    try:
        db = database.SessionLocal()

        # Parse the week start date
        start_date = datetime.strptime(week_start, "%Y-%m-%d")

        # Get all 7 days
        daily_summaries = []
        for i in range(7):
            current_date = start_date + timedelta(days=i)
            date_str = current_date.strftime("%Y-%m-%d")

            signups = _day_signups(db, date_str)

            # Get messages
            messages = (
                db.query(models.DailyMessage)
                .filter(
                    models.DailyMessage.date == date_str,
                    models.DailyMessage.is_active == 1,
                )
                .order_by(models.DailyMessage.message_time)
                .all()
            )

            daily_summaries.append(
                schemas.DailySignupWithMessages(
                    date=date_str,
                    signups=[schemas.DailySignupResponse.from_orm(signup) for signup in signups],
                    total_count=len(signups),
                    messages=[schemas.DailyMessageResponse.from_orm(message) for message in messages],
                    message_count=len(messages),
                    recently_dropped=recently_dropped_for_day(db, date_str),
                )
            )

        return schemas.WeeklySignupWithMessagesView(week_start=week_start, daily_summaries=daily_summaries)

    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Invalid date format: {e!s}")
    except Exception as e:
        logger.error(f"Error getting weekly data with messages: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get weekly data: {e!s}")
    finally:
        db.close()
