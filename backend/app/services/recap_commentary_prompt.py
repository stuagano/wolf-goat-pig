"""Sunday email asking commissioners to add recap commentary before Monday's recap.

GitHub Actions cron → /internal/jobs/weekly-recap-commentary-prompt. Targets the
same week_start Monday's weekly-summaries job will cover. A per-(week, player)
log makes reruns safe. Dry runs send nothing and record nothing.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from ..models import PlayerProfile, WeeklyRecapCommentaryPromptSend
from ..utils.time import CLUB_TZ, utc_now
from .email_service import get_email_service
from .weekly_highlights import week_window

logger = logging.getLogger(__name__)


def prompt_week_window(now_utc: datetime) -> tuple[str, str]:
    """Week the upcoming Monday recap will cover.

    Monday's job uses week_window() for the most recently completed Mon–Sun
    Pacific week. On Sunday evening that week is still in progress, so
    week_window(now) would return the previous week. Advance to the next
    Pacific Monday (or stay on today if it is already Monday) and reuse
    week_window so the prompt matches the recap it goes into.
    """
    today = now_utc.replace(tzinfo=UTC).astimezone(CLUB_TZ).date()
    days_until_monday = (7 - today.weekday()) % 7
    recap_monday = today + timedelta(days=days_until_monday)
    monday_noon = datetime(recap_monday.year, recap_monday.month, recap_monday.day, 12, 0, tzinfo=CLUB_TZ)
    return week_window(monday_noon.astimezone(UTC).replace(tzinfo=None))


def _auth0_counts(db: Session) -> dict[str, int]:
    counts: dict[str, int] = {}
    for profile in db.query(PlayerProfile).all():
        auth0_id = (profile.preferences or {}).get("auth0_id")
        if auth0_id:
            counts[auth0_id] = counts.get(auth0_id, 0) + 1
    return counts


def get_prompt_recipients(db: Session) -> list[PlayerProfile]:
    """Active, uniquely linked commissioners with an email.

    The commissioner role is only honored on exactly one active profile linked
    to the login. Prompting anyone else would send a link they cannot open.
    """
    counts = _auth0_counts(db)
    recipients = []
    for profile in (
        db.query(PlayerProfile)
        .filter(
            PlayerProfile.commissioner_granted == 1,
            PlayerProfile.is_active == 1,
            PlayerProfile.email.isnot(None),
            PlayerProfile.email != "",
        )
        .order_by(PlayerProfile.id)
        .all()
    ):
        auth0_id = (profile.preferences or {}).get("auth0_id")
        if auth0_id and counts.get(auth0_id) == 1:
            recipients.append(profile)
    return recipients


def run(db: Session, *, now: datetime | None = None, email_service=None, dry_run: bool = False) -> dict[str, Any]:
    """Email each eligible commissioner a link to add commentary for this week's recap."""
    week_start, _week_end = prompt_week_window(now or utc_now())
    recipients = get_prompt_recipients(db)
    already = {
        pid
        for (pid,) in db.query(WeeklyRecapCommentaryPromptSend.player_profile_id).filter(
            WeeklyRecapCommentaryPromptSend.week_start == week_start
        )
    }
    pending = [p for p in recipients if p.id not in already]

    if dry_run:
        return {
            "dry_run": True,
            "week_start": week_start,
            "recipient_count": len(pending),
            "already_sent": len(already),
        }

    if not recipients:
        return {"week_start": week_start, "sent": 0, "reason": "no_commissioners"}

    email_service = email_service or get_email_service()
    if not email_service.is_configured():
        logger.warning("Recap commentary prompt for %s skipped: email service not configured", week_start)
        return {"week_start": week_start, "sent": 0, "reason": "email_not_configured"}

    sent = failed = 0
    for player in pending:
        try:
            ok = email_service.send_recap_commentary_prompt(
                to_email=player.email,
                player_name=player.name or "Commissioner",
                week_start=week_start,
            )
        except Exception as e:
            logger.error("Recap commentary prompt to player %s raised: %s", player.id, e)
            ok = False
        if ok:
            db.add(
                WeeklyRecapCommentaryPromptSend(
                    week_start=week_start, player_profile_id=player.id, sent_at=utc_now().isoformat()
                )
            )
            db.commit()
            sent += 1
        else:
            failed += 1

    logger.info("Recap commentary prompt %s: sent=%d failed=%d already=%d", week_start, sent, failed, len(already))
    return {"week_start": week_start, "sent": sent, "failed": failed, "already_sent": len(already)}
