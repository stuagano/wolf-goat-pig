"""Season card, completed-season champions, and archive name links."""

import json
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import get_db
from app.routers import players
from app.services.member_aliases import ARCHIVE_NAME_ALIASES, apply_recorded_aliases
from app.services.season_card import (
    ARCHIVE_PATH,
    CURRENT_SEASON,
    SeasonBounds,
    build_player_card,
    career_source_rounds,
    championships,
    season_for_date,
    season_name,
    window_season,
    workbook_rounds_missing_from,
)
from app.services.unified_data_service import UnifiedDataService, UnifiedRound

SHEET_START = date(2026, 7, 20)
BOUNDS = SeasonBounds(SHEET_START, None, CURRENT_SEASON)


def _round(day: str, member: str, score: float, source: str = "historical_sheet", player_id: int | None = None):
    return SimpleNamespace(
        date_sortable=day,
        member=member,
        score=score,
        source=source,
        player_id=player_id,
        score_eligible=True,
    )


def test_later_seasons_are_derived_from_july_first():
    """Aug 2027 and Feb 2028 are the 2027-2028 season. June 2027 is still 2026-2027."""
    assert season_for_date(date(2027, 8, 1)) == "2027-2028"
    assert season_for_date(date(2028, 2, 1)) == "2027-2028"
    assert window_season(date(2027, 8, 1)) == "2027-2028"
    assert season_for_date(date(2027, 6, 30)) == "2026-2027"
    assert season_for_date(date(2027, 7, 1)) == "2027-2028"
    assert season_for_date(date(2026, 7, 20)) == "2026-2027"
    assert season_for_date(date(2026, 4, 9)) == "2025-2026"


def test_workbook_window_and_the_december_exception():
    """2018-12-31 is inside the 2018-2019 range and still belongs to the 2017-2018 book."""
    july = _round("2026-07-19", "Steve Sutorius", 10)
    opening = _round("2026-07-20", "Steve Sutorius", 10, source="primary_sheet")
    leftover = _round("2018-12-31", "Bob", 8)
    assert season_name(july, BOUNDS) == "2025-2026"
    assert season_name(opening, BOUNDS) == "2026-2027"
    assert season_name(leftover, BOUNDS) == "2017-2018"


def test_a_tie_shares_the_title_and_the_open_season_does_not():
    labeled = [
        ("2025-2026", _round("2025-08-01", "Steve Sutorius", 10)),
        ("2025-2026", _round("2025-08-02", "Brett Saks", 10)),
        ("2025-2026", _round("2025-08-03", "Allen Avery", 4)),
        ("2026-2027", _round("2026-08-01", "Steve Sutorius", 50, source="primary_sheet")),
        ("2026-2027", _round("2026-08-02", "Brett Saks", 1, source="primary_sheet")),
    ]
    assert championships(labeled)["2025-2026"] == ["Brett Saks", "Steve Sutorius"]
    card = build_player_card(labeled, "Steve Sutorius", None, CURRENT_SEASON)
    by_season = {line["season"]: line for line in card["season_lines"]}
    assert by_season["2025-2026"]["finish"] == 1
    assert by_season["2025-2026"]["tied"] is True
    assert by_season["2025-2026"]["field_size"] == 3
    assert by_season["2026-2027"]["current"] is True
    assert by_season["2026-2027"]["finish"] == 1
    assert card["championships"] == ["2025-2026"]
    assert by_season["Career"]["rounds"] == 2
    assert by_season["Career"]["quarters"] == 60
    assert by_season["Career"]["finish"] is None


def test_archive_champions_match_the_workbooks():
    """Most quarters per completed workbook. Steve Sutorius leads 2025-2026."""
    rows = json.loads(ARCHIVE_PATH.read_text())
    labeled = []
    for row in rows:
        raw = _round(row["date"], row["member"], row["score"])
        member = ARCHIVE_NAME_ALIASES.get(row["member"].strip().casefold(), row["member"])
        labeled.append((season_name(raw, BOUNDS), _round(row["date"], member, row["score"])))
    assert championships(labeled) == {
        "2017-2018": ["Terry Fuerst"],
        "2018-2019": ["Terry Fuerst"],
        "2019-2020": ["Terry Fuerst"],
        "2020-2021": ["Terry Fuerst"],
        "2021-2022": ["Bill Ackerley"],
        "2022-2023": ["Bill Ackerley"],
        "2023-2024": ["Tyson Thielman"],
        "2024-2025": ["Brett Saks"],
        "2025-2026": ["Steve Sutorius"],
    }
    stuart = {
        line["season"]: line for line in build_player_card(labeled, "Stuart Gano", None, CURRENT_SEASON)["season_lines"]
    }
    assert (stuart["2024-2025"]["rounds"], stuart["2024-2025"]["quarters"], stuart["2024-2025"]["finish"]) == (
        11,
        -778,
        77,
    )
    assert (stuart["2025-2026"]["rounds"], stuart["2025-2026"]["quarters"], stuart["2025-2026"]["best"]) == (
        58,
        -2913,
        716,
    )


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _profile(db: Session, name: str) -> models.PlayerProfile:
    player = models.PlayerProfile(
        name=name,
        legacy_name=name,
        handicap=10,
        is_active=1,
        is_ai=0,
        created_at="2026-01-01T00:00:00",
    )
    db.add(player)
    db.flush()
    return player


def _legacy(db: Session, day: str, member: str, score: int, source: str) -> None:
    db.add(
        models.LegacyRound(
            date=day,
            group="A",
            member=member,
            score=score,
            location="Wing Point",
            source=source,
            status="attested",
            synced_at="2026-07-20T00:00:00",
            created_at="2026-07-20T00:00:00",
        )
    )


def test_archive_links_the_unambiguous_names_and_leaves_the_rest(db):
    terry = _profile(db, "Terry Fuerst")
    _profile(db, "Jeff Green")
    _profile(db, "Bill Ackerley")
    _profile(db, "Steve Sutorius")
    for day, member, score, source in (
        ("2017-06-21", "Terry", 10, "historical_sheet"),
        ("2020-08-01", "Terry F", 4, "historical_sheet"),
        ("2017-06-21", "Jeff", 8, "historical_sheet"),
        ("2020-08-01", "Jeff G", 6, "historical_sheet"),
        ("2018-06-23", "Bill", 3, "historical_sheet"),
        ("2020-08-01", "Bill A", 5, "historical_sheet"),
        ("2020-08-01", "Steve S", 9, "historical_sheet"),
        ("2017-06-21", "Tyson", 2, "historical_sheet"),
        ("2017-06-21", "Jerry Jones", 1, "historical_sheet"),
        ("2026-07-20", "Terry", 7, "primary_sheet"),
        ("2026-04-09", "Jeff", -132, "database"),
    ):
        _legacy(db, day, member, score, source)
    db.commit()

    shown = UnifiedDataService(db).display_rounds(UnifiedDataService(db).get_all_rounds())
    linked = {(row.source, row.member) for row in shown}
    assert ("historical_sheet", "Terry Fuerst") in linked
    assert ("historical_sheet", "Jeff Green") in linked  # Jeff G only
    assert ("historical_sheet", "Jeff") in linked
    assert ("historical_sheet", "Bill") in linked
    assert ("historical_sheet", "Bill Ackerley") in linked
    assert ("historical_sheet", "Steve Sutorius") in linked
    assert ("historical_sheet", "Tyson") in linked
    assert ("historical_sheet", "Jerry Jones") in linked
    assert ("primary_sheet", "Terry") in linked
    assert ("primary_sheet", "Terry Fuerst") not in linked
    terry_rows = [row for row in shown if row.member == "Terry Fuerst"]
    assert {row.player_id for row in terry_rows} == {terry.id}


def test_profile_keeps_the_current_season_and_adds_the_card(db):
    steve = _profile(db, "Steve Sutorius")
    _profile(db, "Brett Saks")
    _legacy(db, "2025-08-01", "Steve Sutorius", 40, "historical_sheet")
    _legacy(db, "2025-08-01", "Brett Saks", 10, "historical_sheet")
    _legacy(db, "2026-07-20", "Steve Sutorius", 5, "primary_sheet")
    _legacy(db, "2026-07-20", "Brett Saks", 1, "primary_sheet")
    db.commit()

    app = FastAPI()
    app.include_router(players.router)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    body = client.get(f"/players/{steve.id}/public-profile").json()
    assert (body["history_summary"]["scored_rounds"], body["history_summary"]["total_quarters"]) == (1, 5)
    lines = {line["season"]: line for line in body["season_lines"]}
    assert lines["2025-2026"]["quarters"] == 40
    assert lines["2025-2026"]["finish"] == 1
    assert lines["2026-2027"]["current"] is True
    assert lines["2026-2027"]["quarters"] == 5
    assert lines["Career"]["rounds"] == 2
    assert body["championships"] == ["2025-2026"]
    assert body["last_played"] == "2026-07-20"
    assert "first_played" not in body
    champions = {row["name"]: row for row in client.get("/players/season-champions").json()}
    assert champions["Steve Sutorius"]["seasons"] == ["2025-2026"]
    assert champions["Steve Sutorius"]["player_id"] == steve.id
    assert "2026-2027" not in {season for row in champions.values() for season in row["seasons"]}


def test_last_played_uses_every_source_and_ignores_the_account_column(db):
    """Terry's column is empty. Archive 'Terry' still counts; a bare sheet 'Terry' does not."""
    terry = _profile(db, "Terry Fuerst")
    terry.last_played = None
    terry.created_at = "2025-10-14T17:52:33.099769"
    _profile(db, "Mark Richardson")
    _legacy(db, "2017-06-21", "Terry", 5, "historical_sheet")
    _legacy(db, "1900-01-01", "Terry Fuerst", 1, "historical_sheet")
    _legacy(db, "2026-06-26", "Terry Fuerst", 4, "database")
    _legacy(db, "2026-12-02", "Terry Fuerst", 38, "primary_sheet")
    _legacy(db, "2026-12-06", "Terry", 9, "primary_sheet")
    _legacy(db, "2026-12-08", "Mark Richardson", 12, "primary_sheet")
    db.commit()

    app = FastAPI()
    app.include_router(players.router)
    app.dependency_overrides[get_db] = lambda: db
    body = TestClient(app).get(f"/players/{terry.id}/public-profile").json()
    assert body["last_played"] == "2026-12-02"
    assert body["created_at"] == "2025-10-14T17:52:33.099769"
    assert "first_played" not in body


def test_last_played_stays_empty_when_the_service_cannot_list_rounds():
    from unittest.mock import MagicMock

    from app.services.season_card import latest_played_on

    assert latest_played_on(MagicMock(), "Terry Fuerst", 10, match_name=True) is None


def test_one_player_id_is_one_finish_even_when_the_scorecard_uses_two_names():
    """Accepted cards can store the same profile under a different display name."""
    labeled = [
        ("2025-2026", _round("2025-08-01", "Steve Sutorius", 30, player_id=7)),
        ("2025-2026", _round("2025-08-02", "Stephen Sutorius", 30, player_id=7)),
        ("2025-2026", _round("2025-08-03", "Brett Saks", 45, player_id=9)),
    ]
    steve = build_player_card(labeled, "Steve Sutorius", 7, CURRENT_SEASON)
    brett = build_player_card(labeled, "Brett Saks", 9, CURRENT_SEASON)
    assert steve["season_lines"][0]["quarters"] == 60
    assert steve["season_lines"][0]["finish"] == 1
    assert brett["season_lines"][0]["finish"] == 2
    assert championships(labeled)["2025-2026"] == ["Stephen Sutorius"]


def test_a_legacy_name_mismatch_keeps_the_scorecard_player_id(db):
    from app.services.season_card import champions_for_service
    from app.services.unified_data_service import UnifiedRound

    steve = _profile(db, "Stephen Sutorius")
    steve.legacy_name = "Steve Sutorius"
    db.commit()
    card = UnifiedRound(
        date="1-Aug",
        date_sortable="2025-08-01",
        group="A",
        member="Stephen Sutorius",
        score=10,
        location="Wing Point",
        source="historical_sheet",
        player_id=steve.id,
    )
    service = UnifiedDataService(db)
    service.get_all_rounds = lambda: [card]

    # The name index only claims the legacy name. The scorecard id still wins.
    shown = champions_for_service(service)
    assert shown == [{"player_id": steve.id, "name": "Stephen Sutorius", "seasons": ["2025-2026"]}]


def test_archive_alias_does_not_claim_an_unlinked_canonical_guest(db):
    from app.services.unified_data_service import UnifiedRound

    terry = _profile(db, "Terry Fuerst")
    db.commit()

    def row(day: str, source: str) -> UnifiedRound:
        return UnifiedRound(
            date="1-Aug",
            date_sortable=day,
            group="A",
            member="Terry",
            score=4,
            location="",
            source=source,
        )

    shown = {
        item.source: item
        for item in apply_recorded_aliases([row("2026-08-01", "canonical"), row("2018-06-23", "historical_sheet")], db)
    }
    assert shown["canonical"].member == "Terry"
    assert shown["canonical"].player_id is None
    assert shown["historical_sheet"].member == "Terry Fuerst"
    assert shown["historical_sheet"].player_id == terry.id


def test_canonical_career_adds_workbook_rows_without_repeating_a_canonical_round():
    canonical = _round("2026-08-01", "Steve Sutorius", 5, source="canonical", player_id=8)
    copied = _round("2026-08-01", "Terry", 5, source="historical_sheet", player_id=8)
    workbook = _round("2018-06-23", "Terry", 9, source="historical_sheet")
    sheet = _round("2026-08-01", "Steve Sutorius", 5, source="primary_sheet", player_id=8)
    extra = workbook_rounds_missing_from([canonical], [copied, workbook, sheet])
    assert [row.member for row in extra] == ["Terry"]
    assert extra[0].date_sortable == "2018-06-23"

    class _Service:
        def get_all_rounds(self):
            return [canonical]

        def get_legacy_rounds(self, include_database=True):
            return [copied, workbook, sheet]

        def _get_db(self):
            return object()

    from app.services import canonical_round_reads

    original = canonical_round_reads.canonical_mode
    canonical_round_reads.canonical_mode = lambda _db: True
    try:
        rows = career_source_rounds(_Service())
    finally:
        canonical_round_reads.canonical_mode = original
    assert [row.date_sortable for row in rows] == ["2026-08-01", "2018-06-23"]


NEW_ARCHIVE_LINKS = {
    "Goldy": "Mike Goldsberry",
    "Mike G": "Mike Goldsberry",
    "Mike M": "Mike Morgan",
    "Tyson": "Tyson Thielman",
    "Tyson T": "Tyson Thielman",
    "Dan Anderson": "Daniel Anderson",
    "Kevin G": "Kevin Gent",
    "George J": "George Jage",
    "Brian R": "Brian Rice",
    "Doug M": "Doug McCombs",
    "Tom C": "Tom Crowley",
    "Allen A": "Allen Avery",
    "Scott S": "Scott Stover",
    "Tim M": "Tim Mcfadden",
    "Greg L": "Greg Lockett",
    "Dave G": "Dave Gruber",
    "Bruce N": "Bruce Nitsche",
    "Chip H": "Chip Halbert",
    "Patrick H": "Patrick Hopp",
    "Pete R": "Pete Raustein",
    "Aaron J": "Aaron Jones",
    "Andy P": "Andy Pendelton",
    "Brian M": "Brian Moore",
    "Mike Killegrew": "Mike Killigrew",
    "Andy Pendleton": "Andy Pendelton",
    "Pete Raustien": "Pete Raustein",
    "Bob S": "Bob Silver",
}


def test_new_archive_aliases_resolve_to_one_profile(db):
    """Every linked nickname rewrites to its roster name and attaches that profile."""
    profiles = {target: _profile(db, target) for target in set(NEW_ARCHIVE_LINKS.values())}
    db.commit()

    def row(day: str, member: str) -> UnifiedRound:
        return UnifiedRound(
            date="1-Aug",
            date_sortable=day,
            group="A",
            member=member,
            score=4,
            location="",
            source="historical_sheet",
        )

    shown = apply_recorded_aliases([row("2020-08-01", alias) for alias in NEW_ARCHIVE_LINKS], db)
    assert len(shown) == len(NEW_ARCHIVE_LINKS)
    for before, after in zip([row("2020-08-01", alias) for alias in NEW_ARCHIVE_LINKS], shown, strict=True):
        target = NEW_ARCHIVE_LINKS[before.member]
        assert after.member == target
        assert after.player_id == profiles[target].id


def test_merged_names_never_share_a_game_in_the_archive():
    """Two spellings of one person in one game would mean they are different people."""
    forms: dict[str, set[str]] = {}
    for alias, target in ARCHIVE_NAME_ALIASES.items():
        forms.setdefault(target.casefold(), set()).update({alias, target.casefold()})

    games: dict[tuple, set[str]] = {}
    for row in json.loads(ARCHIVE_PATH.read_text()):
        key = (row["date"], row["group"], row["location"])
        games.setdefault(key, set()).add(" ".join(row["member"].split()).casefold())

    for target, names in forms.items():
        for game, present in games.items():
            clash = present & names
            assert len(clash) <= 1, f"{target} appears as {sorted(clash)} in {game}"


def test_bare_ambiguous_names_stay_unlinked(db):
    """Bill, Paul, Bob, Jeff, Scott, and X name more than one person; they stay as written."""
    _profile(db, "Terry Fuerst")
    _profile(db, "Jeff Green")
    db.commit()

    def row(member: str) -> UnifiedRound:
        return UnifiedRound(
            date="21-Jun",
            date_sortable="2017-06-21",
            group="A",
            member=member,
            score=4,
            location="",
            source="historical_sheet",
        )

    bare = ["Bill", "Paul", "Bob", "Jeff", "Scott", "X"]
    shown = apply_recorded_aliases([row(member) for member in bare], db)
    assert [(item.member, item.player_id) for item in shown] == [(member, None) for member in bare]


def test_pigeons_is_never_aliased_to_a_player(db):
    """Pigeons is the workbooks' guest subtotal, not a person."""
    assert "pigeons" not in ARCHIVE_NAME_ALIASES
    _profile(db, "Terry Fuerst")
    db.commit()
    pigeons = UnifiedRound(
        date="21-Jun",
        date_sortable="2017-06-21",
        group="A",
        member="Pigeons",
        score=4,
        location="",
        source="historical_sheet",
    )
    (shown,) = apply_recorded_aliases([pigeons], db)
    assert shown.member == "Pigeons"
    assert shown.player_id is None


def test_a_merged_player_card_combines_every_spelling():
    """Goldy, Mike G, and Mike Goldsberry rows roll up to one career."""
    labeled = [
        ("2019-2020", _round("2020-01-05", "Goldy", 10, player_id=7)),
        ("2020-2021", _round("2020-08-04", "Mike G", 20, player_id=7)),
        ("2021-2022", _round("2021-08-01", "Mike Goldsberry", 30, player_id=7)),
    ]
    card = build_player_card(labeled, "Mike Goldsberry", 7, CURRENT_SEASON)
    by_season = {line["season"]: line for line in card["season_lines"]}
    assert by_season["Career"]["rounds"] == 3
    assert by_season["Career"]["quarters"] == 60
    assert by_season["2019-2020"]["quarters"] == 10
    assert by_season["2020-2021"]["quarters"] == 20
    assert by_season["2021-2022"]["quarters"] == 30
