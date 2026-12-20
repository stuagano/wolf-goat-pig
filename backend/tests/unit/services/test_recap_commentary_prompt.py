"""Sunday commissioner commentary prompt: recipients, week_start, dedup, dry run."""

from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base, PlayerProfile, WeeklyRecapCommentaryPromptSend
from app.services import recap_commentary_prompt as prompt
from app.services import weekly_highlights as wh

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Monday 04:00 UTC == Sunday 9pm PDT. Monday's recap will cover 2026-10-05.
SUNDAY_EVENING = datetime(2026, 10, 12, 4, 0)
MONDAY_NOON = datetime(2026, 10, 12, 19, 0)


@pytest.fixture
def db():
    Base.metadata.create_all(bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


class StubEmailService:
    def __init__(self, configured=True):
        self.configured = configured
        self.sent = []

    def is_configured(self):
        return self.configured

    def send_recap_commentary_prompt(self, *, to_email, player_name, week_start):
        self.sent.append({"to_email": to_email, "player_name": player_name, "week_start": week_start})
        return True


def make_commissioner(db, name, email, *, auth0_id, active=1, granted=1, extra=None):
    player = PlayerProfile(
        name=name,
        email=email,
        is_active=active,
        commissioner_granted=granted,
        preferences={"auth0_id": auth0_id} if auth0_id else {},
        created_at="2026-01-01T00:00:00",
    )
    db.add(player)
    db.commit()
    db.refresh(player)
    if extra:
        db.add(extra)
        db.commit()
    return player


def test_prompt_week_matches_monday_recap_week():
    assert prompt.prompt_week_window(SUNDAY_EVENING) == wh.week_window(MONDAY_NOON)
    assert prompt.prompt_week_window(SUNDAY_EVENING)[0] == "2026-10-05"


def test_emails_each_eligible_commissioner_with_week_link(db):
    make_commissioner(db, "Pat", "pat@x.com", auth0_id="auth0|pat")
    make_commissioner(db, "Sam", "sam@x.com", auth0_id="auth0|sam")
    stub = StubEmailService()

    result = prompt.run(db, now=SUNDAY_EVENING, email_service=stub)

    assert result["week_start"] == "2026-10-05"
    assert result["sent"] == 2
    assert sorted(item["to_email"] for item in stub.sent) == ["pat@x.com", "sam@x.com"]
    assert {item["week_start"] for item in stub.sent} == {"2026-10-05"}
    assert db.query(WeeklyRecapCommentaryPromptSend).count() == 2


def test_skips_inactive_unlinked_shared_and_emailless_commissioners(db):
    make_commissioner(db, "Pat", "pat@x.com", auth0_id="auth0|pat")
    make_commissioner(db, "Retired", "old@x.com", auth0_id="auth0|old", active=0)
    make_commissioner(db, "Unlinked", "none@x.com", auth0_id=None)
    make_commissioner(db, "NoEmail", None, auth0_id="auth0|noemail")
    make_commissioner(db, "SharedA", "a@x.com", auth0_id="auth0|shared")
    make_commissioner(db, "SharedB", "b@x.com", auth0_id="auth0|shared")
    stub = StubEmailService()

    result = prompt.run(db, now=SUNDAY_EVENING, email_service=stub)

    assert result["sent"] == 1
    assert [item["to_email"] for item in stub.sent] == ["pat@x.com"]


def test_no_commissioners_sends_nothing(db):
    stub = StubEmailService()
    result = prompt.run(db, now=SUNDAY_EVENING, email_service=stub)
    assert result["reason"] == "no_commissioners"
    assert stub.sent == []
    assert db.query(WeeklyRecapCommentaryPromptSend).count() == 0


def test_second_run_for_same_week_sends_nothing(db):
    make_commissioner(db, "Pat", "pat@x.com", auth0_id="auth0|pat")
    stub = StubEmailService()
    prompt.run(db, now=SUNDAY_EVENING, email_service=stub)
    second = prompt.run(db, now=SUNDAY_EVENING, email_service=stub)
    assert second["sent"] == 0
    assert second["already_sent"] == 1
    assert len(stub.sent) == 1


def test_dry_run_sends_and_records_nothing(db):
    make_commissioner(db, "Pat", "pat@x.com", auth0_id="auth0|pat")
    stub = StubEmailService()
    result = prompt.run(db, now=SUNDAY_EVENING, email_service=stub, dry_run=True)
    assert result["dry_run"] is True
    assert result["recipient_count"] == 1
    assert stub.sent == []
    assert db.query(WeeklyRecapCommentaryPromptSend).count() == 0
