"""A date and group find one foursome. Two courses on that tee time stay separate."""

from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import get_db
from app.routers import round_stories
from app.services.round_identity import course_name


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _row(member, score, day, group="A", location="Wing Point"):
    return SimpleNamespace(
        date=day,
        date_sortable=day,
        group=group,
        member=member,
        score=score,
        location=location,
        game_id=None,
        player_id=None,
    )


class _Rounds:
    def __init__(self, rows):
        self.rows = rows

    def get_all_rounds(self):
        return list(self.rows)

    def get_season_rounds(self):
        return list(self.rows)

    def display_rounds(self, rows):
        return list(rows)


def test_course_names_share_the_known_spellings():
    assert course_name("Wing Point") == course_name("Wing Point Golf & Country Club")
    assert course_name("Florence Golf Club") == course_name("Florence Golf Links")
    assert course_name("Reserve Club") == course_name("The Reserve")
    assert course_name("") == ""
    assert course_name("Wing Point") != course_name("Gold Mountain")


def test_one_foursome_opens_without_its_location_and_keeps_the_stored_comment():
    db = _session()
    author = models.PlayerProfile(name="Jeff", handicap=10, is_active=1, is_ai=0, created_at="2018-01-01T00:00:00")
    db.add(author)
    db.flush()
    comment = models.RoundComment(
        round_date="2019-08-30",
        round_group="A",
        location="Wing Point",
        author_profile_id=author.id,
        body="Same card.",
        created_at="2019-08-30T18:00:00",
    )
    db.add(comment)
    db.flush()
    db.add(
        models.RoundReaction(
            round_date="2019-08-30",
            round_group="A",
            location="Wing Point",
            profile_id=author.id,
            emoji="🔥",
            created_at="2019-08-30T18:01:00",
        )
    )
    blank = [
        _row("Terry", 5, "2018-06-01", group="B", location=""),
        _row("Bob", 1, "2018-06-01", group="B", location=""),
    ]
    wing = [
        _row("Mark", 10, "2019-08-30", location="Wing Point"),
        _row("Terry", 4, "2019-08-30", location="Wing Point"),
    ]
    split = [
        _row("Mark", 10, "2020-07-04", location="Wing Point"),
        _row("Terry", 4, "2020-07-04", location="Wing Point"),
        _row("Bob", 8, "2020-07-04", location="Gold Mountain"),
        _row("Scott", 2, "2020-07-04", location="Gold Mountain"),
    ]
    db.commit()

    app = FastAPI()
    app.include_router(round_stories.router)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    with patch("app.routers.round_stories.get_unified_data_service", return_value=_Rounds(blank + wing + split)):
        blank_round = client.get("/data/rounds/2018-06-01/B")
        mismatched = client.get("/data/rounds/2019-08-30/A", params={"location": "Gold Mountain"})
        long_name = client.get(
            "/data/rounds/2019-08-30/A",
            params={"location": "Wing Point Golf & Country Club"},
        )
        missing_course = client.get("/data/rounds/2020-07-04/A")
        wing_only = client.get("/data/rounds/2020-07-04/A", params={"location": "Wing Point"})
        mountain = client.get("/data/rounds/2020-07-04/A", params={"location": "Gold Mountain"})

    assert blank_round.status_code == 200
    assert {player["member"] for player in blank_round.json()["players"]} == {"Terry", "Bob"}
    assert mismatched.status_code == 200
    assert mismatched.json()["location"] == "Wing Point"
    assert long_name.status_code == 200
    assert [player["member"] for player in long_name.json()["players"]] == ["Mark", "Terry"]
    assert long_name.json()["comments"][0]["body"] == "Same card."
    assert long_name.json()["reactions"][0]["emoji"] == "🔥"
    assert missing_course.status_code == 404
    assert {player["member"] for player in wing_only.json()["players"]} == {"Mark", "Terry"}
    assert {player["member"] for player in mountain.json()["players"]} == {"Bob", "Scott"}
    db.refresh(comment)
    assert comment.location == "Wing Point"
