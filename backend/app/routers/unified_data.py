"""API routes for unified data access.

These endpoints provide a unified view of all game data from:
- Primary spreadsheet (legacy data)
- Writable spreadsheet (transition data)
- Application database (app-recorded games)

Data is automatically deduplicated based on date/group/member/score.
"""

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..services.auth_service import get_current_auth0_user, get_current_user
from ..services.livsow_service import get_livsow_leaderboard, get_livsow_team_map
from ..services.livsow_transactions import LIVSOW_SEASON, check_and_record_snapshot, describe_transaction
from ..services.player_name_index import profile_id_for_member, profile_ids_by_member
from ..services.spreadsheet_sync_service import PRIMARY_SHEET_ID, PRIMARY_SHEET_TAB_GID
from ..services.unified_data_service import get_unified_data_service, shown_rounds
from ..utils.admin_auth import admin_role, is_admin_role, require_admin
from ..utils.job_auth import require_admin_or_job_token
from ..utils.time import utc_now

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/data",
    tags=["data"],
)


class UnifiedRoundResponse(BaseModel):
    """A round result from any source."""

    date: str
    date_sortable: str | None
    group: str
    member: str
    score: float | None
    score_eligible: bool = True
    detail_coverage: str | None = None
    participant_id: str | None = None
    location: str | None
    duration: str | None = None
    source: str
    game_id: str | None = None


class UnifiedLeaderboardEntryResponse(BaseModel):
    """A player's aggregated stats."""

    rank: int
    member: str
    player_id: int | None = None
    quarters: float
    rounds: int
    average: float | None
    best_round: float | None
    worst_round: float | None
    known_participation_count: int = 0
    incomplete_round_count: int = 0
    sources: list[str]


class SeasonScoreResponse(BaseModel):
    """One player's result in a single scored round."""

    date: str
    date_sortable: str | None
    member: str
    player_id: int | None = None
    quarters: float
    location: str | None
    group: str
    game_id: str | None = None


class SeasonGamePlayerResponse(BaseModel):
    member: str
    player_id: int | None = None
    participant_id: str | None = None
    score_eligible: bool = True
    quarters: float | None


class SeasonGameResponse(BaseModel):
    """A foursome (or group) on one day at one course."""

    date: str
    date_sortable: str | None
    location: str | None
    group: str
    players: list[SeasonGamePlayerResponse]
    game_id: str | None = None


class DataSourceStatus(BaseModel):
    """Status of a data source."""

    available: bool
    record_count: int
    id: str | None = None
    error: str | None = None


class DataStatusResponse(BaseModel):
    """Status of all data sources."""

    primary_sheet: DataSourceStatus
    writable_sheet: DataSourceStatus
    database: DataSourceStatus
    unified_total: int
    deduplicated_total: int


@router.get("/leaderboard", response_model=list[UnifiedLeaderboardEntryResponse])
def get_unified_leaderboard(
    limit: int = Query(50, ge=1, le=200, description="Maximum number of players"),
    db: Session = Depends(get_db),
) -> Any:
    """Get the unified leaderboard from all data sources.

    This merges and deduplicates data from:
    - Primary spreadsheet (read-only legacy data)
    - Writable spreadsheet (app-entered transition data)
    - Database (games recorded in the app)

    Returns players sorted by total quarters (highest first).
    """
    service = get_unified_data_service(db=db)
    leaderboard = service.get_unified_leaderboard()
    names = profile_ids_by_member(db)

    return [
        UnifiedLeaderboardEntryResponse(
            rank=i + 1,
            member=entry.member,
            player_id=entry.player_id if entry.sources == {"canonical"} else profile_id_for_member(entry.member, names),
            known_participation_count=entry.known_participation_count,
            incomplete_round_count=entry.incomplete_round_count,
            quarters=entry.quarters,
            rounds=entry.rounds,
            # Precise ratio. Clients round the displayed average once.
            average=entry.average,
            best_round=entry.best_round,
            worst_round=entry.worst_round,
            sources=list(entry.sources),
        )
        for i, entry in enumerate(leaderboard[:limit])
    ]


class AllTimeBestSeason(BaseModel):
    """A player's highest single-season total."""

    season: str
    quarters: float


class AllTimeEntry(BaseModel):
    """One player's all-time line across every archived season plus the current one."""

    rank: int
    member: str
    player_id: int | None = None
    total_quarters: float
    games_played: int
    average_per_game: float
    seasons_played: int
    titles: list[str]
    best_season: AllTimeBestSeason | None = None


class AllTimeLeaderboardResponse(BaseModel):
    min_games: int
    hidden_count: int
    current_season: str
    seasons_covered: list[str]
    players: list[AllTimeEntry]


@router.get("/leaderboard/all-time", response_model=AllTimeLeaderboardResponse)
def get_all_time_leaderboard(
    min_games: int = Query(10, ge=0, description="Hide players with fewer scored games; 0 shows everyone"),
    db: Session = Depends(get_db),
) -> Any:
    """All-time standings over the nine archived seasons plus current-season results.

    Archive nicknames roll up through the same aliases as a player profile.
    Completed seasons award titles (a tie shares the title); the in-progress
    season never does. Read-only; the current-season /data/leaderboard is unchanged.
    """
    from ..services.all_time_leaderboard import all_time_leaderboard

    service = get_unified_data_service(db=db)
    return all_time_leaderboard(service, min_games=min_games)


class HeadToHeadPlayer(BaseModel):
    """One side of a rivalry: display name and profile id when linked."""

    member: str
    player_id: int | None = None


class HeadToHeadRecord(BaseModel):
    wins: int
    losses: int
    ties: int


class HeadToHeadSeason(HeadToHeadRecord):
    season: str
    games: int
    net_quarters: float


class HeadToHeadGame(BaseModel):
    date: str | None = None
    season: str
    player_a_score: float
    player_b_score: float
    winner: Literal["a", "b", "tie"]


class HeadToHeadResponse(BaseModel):
    player_a: HeadToHeadPlayer
    player_b: HeadToHeadPlayer
    record: HeadToHeadRecord
    games_together: int
    net_quarters: float
    seasons: list[HeadToHeadSeason]
    recent_games: list[HeadToHeadGame]


class RivalEntry(BaseModel):
    member: str
    player_id: int | None = None
    record: HeadToHeadRecord
    games_together: int
    net_quarters: float


class RivalsResponse(BaseModel):
    player: HeadToHeadPlayer
    min_games: int
    rivals: list[RivalEntry]


@router.get("/rivalries/{player}/head-to-head/{opponent}", response_model=HeadToHeadResponse)
def get_archive_head_to_head(
    player: str,
    opponent: str,
    limit: int = Query(10, ge=0, le=200, description="Recent shared games to return"),
    db: Session = Depends(get_db),
) -> Any:
    """Head-to-head record between two players across every season.

    Names resolve the same way as the all-time leaderboard, so roster profiles
    and archive-only players both work. The higher score wins a shared game;
    equal scores are a tie. Read-only; the per-id players_stats endpoints are
    unchanged.
    """
    from ..services.head_to_head import head_to_head

    service = get_unified_data_service(db=db)
    result = head_to_head(service, player, opponent, limit=limit)
    if result is None:
        raise HTTPException(status_code=404, detail="Unknown player or pairing")
    return result


@router.get("/rivalries/{player}", response_model=RivalsResponse)
def get_player_rivals(
    player: str,
    min_games: int = Query(5, ge=0, description="Only rivals with at least this many shared games"),
    limit: int = Query(10, ge=0, le=100),
    db: Session = Depends(get_db),
) -> Any:
    """A player's top rivals by games together, with the record against each."""
    from ..services.head_to_head import rivals

    service = get_unified_data_service(db=db)
    result = rivals(service, player, min_games=min_games, limit=limit)
    if result is None:
        raise HTTPException(status_code=404, detail="Unknown player")
    return result


class CareerSeasonRow(BaseModel):
    """One season on the career page, in season order with a running total."""

    season: str
    games: int
    quarters: float
    average: float
    rank: int
    tied: bool
    field_size: int
    title: bool
    cumulative_quarters: float


class CareerStreaks(BaseModel):
    """Win/loss runs over single games; an even game ends both kinds of run."""

    longest_win: int
    longest_losing: int
    current_type: Literal["win", "loss"] | None = None
    current_length: int


class CareerGame(BaseModel):
    """The player's best or worst single game."""

    quarters: float
    date: str | None = None
    season: str


class CareerResponse(BaseModel):
    member: str
    player_id: int | None = None
    total_quarters: float
    games_played: int
    average_per_game: float
    seasons_played: int
    titles: list[str]
    best_season: AllTimeBestSeason | None = None
    current_season: str
    seasons: list[CareerSeasonRow]
    streaks: CareerStreaks
    best_game: CareerGame | None = None
    worst_game: CareerGame | None = None


@router.get("/careers/{player}", response_model=CareerResponse)
def get_player_career(
    player: str,
    db: Session = Depends(get_db),
) -> Any:
    """One player's career across every archived season plus the current one.

    Names resolve the same way as the all-time leaderboard, so roster profiles
    and archive-only players both work. Totals, titles, and best season match
    the all-time leaderboard. Streaks count consecutive games finished
    positive (win) or negative (loss) in date order; an even game ends both
    runs, and season boundaries do not break a run. Read-only; the per-id
    players_stats endpoints are unchanged.
    """
    from ..services.career import career

    service = get_unified_data_service(db=db)
    result = career(service, player)
    if result is None:
        raise HTTPException(status_code=404, detail="Unknown player")
    return result


def _rounds_for_scope(service: Any, scope: Literal["all", "season"]) -> list[Any]:
    """Default is the current season. ``all`` is every scored round."""
    if scope == "all":
        return shown_rounds(service)
    # Same set as standings, including the no-sheet fallback.
    return service._stats_rounds()


@router.get("/leaderboard/scores", response_model=list[SeasonScoreResponse])
def get_season_extreme_scores(
    kind: Literal["best", "worst"] = Query(..., description="best = largest single-game winnings"),
    limit: int = Query(5, ge=1, le=50, description="How many scores to return"),
    scope: Literal["all", "season"] = Query(
        "season",
        description="season is the current season. all counts every scored round.",
    ),
    db: Session = Depends(get_db),
) -> Any:
    """Largest or smallest single-game quarter totals.

    Best is descending (biggest win first). Worst is ascending (biggest loss first).
    The default is the current season, the same set as the profile card.
    Pass scope=all for every scored round.
    """
    service = get_unified_data_service(db=db)
    ranked = sorted(
        (r for r in _rounds_for_scope(service, scope) if r.score_eligible and r.score is not None),
        key=lambda r: r.score,
        reverse=kind == "best",
    )
    names = profile_ids_by_member(db)
    return [
        SeasonScoreResponse(
            date=r.date,
            date_sortable=r.date_sortable,
            member=r.member,
            player_id=r.player_id if r.source == "canonical" else profile_id_for_member(r.member, names),
            quarters=r.score,
            location=r.location,
            group=r.group,
            game_id=r.game_id,
        )
        for r in ranked[:limit]
    ]


@router.get("/leaderboard/rounds", response_model=list[SeasonGameResponse])
def get_season_round_details(
    scope: Literal["all", "season"] = Query(
        "season",
        description="season is the current season. all counts every scored round.",
    ),
    db: Session = Depends(get_db),
) -> Any:
    """Rounds grouped by date, group, and location.

    Newest rounds come first. Each row lists every player in that group and
    their quarter total, so the client can filter by player, date, score, or location.
    The default is the current season. Pass scope=all for every scored round.
    """
    service = get_unified_data_service(db=db)
    names = profile_ids_by_member(db)
    games: dict[tuple, SeasonGameResponse] = {}
    order: list[tuple] = []
    for r in _rounds_for_scope(service, scope):
        # Date/group/course is not unique for two saved games on the same day.
        identity = r.game_id or r.game_key
        key = (r.date_sortable, r.group, r.location, identity)
        game = games.get(key)
        if game is None:
            game = SeasonGameResponse(
                date=r.date,
                date_sortable=r.date_sortable,
                location=r.location,
                group=r.group,
                game_id=r.game_id,
                players=[],
            )
            games[key] = game
            order.append(key)
        game.players.append(
            SeasonGamePlayerResponse(
                member=r.member,
                player_id=r.player_id if r.source == "canonical" else profile_id_for_member(r.member, names),
                quarters=r.score,
                participant_id=r.participant_id,
                score_eligible=r.score_eligible,
            )
        )
    return [games[key] for key in order]


@router.get("/leaderboard-config")
def get_leaderboard_config() -> Any:
    """Return the configured leaderboard spreadsheet URL.

    This is a public endpoint used by the frontend to build the 'View Spreadsheet' link.
    The sheet ID can be changed via the LEADERBOARD_SHEET_ID env var.
    """
    sheet_url = (
        f"https://docs.google.com/spreadsheets/d/{PRIMARY_SHEET_ID}"
        f"/edit?gid={PRIMARY_SHEET_TAB_GID}#gid={PRIMARY_SHEET_TAB_GID}"
    )
    return {
        "sheet_id": PRIMARY_SHEET_ID,
        "tab_gid": PRIMARY_SHEET_TAB_GID,
        "sheet_url": sheet_url,
    }


@router.get("/livsow/team-map")
def get_livsow_team_map_endpoint() -> Any:
    """Return {player_name: {team, role}} for use in other pages."""
    return get_livsow_team_map()


@router.get("/livsow/leaderboard")
def get_livsow_leaderboard_endpoint(refresh: bool = Query(False), db: Session = Depends(get_db)) -> Any:
    """Return LivSow stableford league standings from the Google Sheet.

    Cached for 15 minutes. Pass ?refresh=true to force a re-fetch.
    Opportunistically checks for roster changes (cheap hash compare) so
    transactions get detected from normal page traffic.
    """
    data = get_livsow_leaderboard(force_refresh=refresh)
    try:
        check_and_record_snapshot(db, data)
    except Exception:
        logger.exception("LivSow snapshot check failed (non-fatal)")
    return data


def _txn_row(t: models.LivSowTransaction) -> dict[str, Any]:
    d = {
        "id": t.id,
        "detected_at": t.detected_at,
        "season": t.season,
        "week": t.week_label,
        "snapshot_id": t.snapshot_id,
        "type": t.type,
        "player": t.player_name,
        "from_team": t.from_team,
        "to_team": t.to_team,
        "from_role": t.from_role,
        "to_role": t.to_role,
        "details": t.details,
    }
    d["description"] = describe_transaction(
        {
            "type": t.type,
            "player_name": t.player_name,
            "from_team": t.from_team,
            "to_team": t.to_team,
            "from_role": t.from_role,
            "to_role": t.to_role,
            "details": t.details,
        }
    )
    return d


def _match_profile_id(sheet_name: str, profiles_by_lower: dict[str, int]) -> int | None:
    """Match a LivSow sheet name to a PlayerProfile id.

    Exact (case-insensitive) first. Fuzzy fallback requires the same first
    name AND a unique close full-name match (ratio >= 0.85) so typo fixes
    link without ever mislinking two different players.
    """
    key = sheet_name.lower().strip()
    if key in profiles_by_lower:
        return profiles_by_lower[key]

    from difflib import SequenceMatcher

    first = key.split()[0] if key.split() else ""
    candidates = [
        (SequenceMatcher(None, key, prof).ratio(), prof)
        for prof in profiles_by_lower
        if prof.split() and prof.split()[0] == first
    ]
    close = [(r, prof) for r, prof in candidates if r >= 0.85]
    if len(close) == 1:
        return profiles_by_lower[close[0][1]]
    return None


def _livsow_slugify(name: str) -> str:
    import re as _re

    return _re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


@router.get("/livsow/transactions")
def get_livsow_transactions(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    player: str | None = Query(None),
    team: str | None = Query(None),
    type: str | None = Query(None),
    db: Session = Depends(get_db),
) -> Any:
    """LivSow transaction log — newest first, baseball-reference style."""
    q = db.query(models.LivSowTransaction).filter(models.LivSowTransaction.deleted.is_(False))
    if player:
        q = q.filter(models.LivSowTransaction.player_name.ilike(f"%{player}%"))
    if team:
        q = q.filter((models.LivSowTransaction.from_team == team) | (models.LivSowTransaction.to_team == team))
    if type:
        q = q.filter(models.LivSowTransaction.type == type)
    total = q.count()
    rows = (
        q.order_by(models.LivSowTransaction.detected_at.desc(), models.LivSowTransaction.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {"total": total, "transactions": [_txn_row(t) for t in rows]}


@router.get("/livsow/teams/{slug}")
def get_livsow_team_detail(slug: str, db: Session = Depends(get_db)) -> Any:
    """Team profile: roster with full stats, rank/total, and team transactions."""
    data = get_livsow_leaderboard()
    team = next((t for t in data.get("teams", []) if _livsow_slugify(t["name"]) == slug), None)
    if team is None:
        raise HTTPException(status_code=404, detail=f"LivSow team not found: {slug}")

    rows = (
        db.query(models.LivSowTransaction)
        .filter(models.LivSowTransaction.deleted.is_(False))
        .order_by(models.LivSowTransaction.detected_at.desc(), models.LivSowTransaction.id.desc())
        .limit(200)
        .all()
    )
    team_txns = [_txn_row(t) for t in rows if t.from_team == team["name"] or t.to_team == team["name"]]

    # Attach app profile ids so the UI can link players to their profile
    # pages. Exact case-insensitive match first; then a conservative fuzzy
    # fallback (handles sheet typos like Thielman/Theilman) — a unique
    # close match with the same first name. Unmatched players render
    # unlinked rather than mislinked.
    players = [dict(p) for p in team.get("players", [])]
    if players:
        profile_rows = db.query(models.PlayerProfile.id, models.PlayerProfile.name).all()
        by_lower = {(name or "").lower(): pid for pid, name in profile_rows}
        for p in players:
            p["profile_id"] = _match_profile_id(p["name"], by_lower)

    captain_name = next((p["name"] for p in team.get("players", []) if p.get("role") == "Captain"), None)
    content = (
        db.query(models.LivSowTeamContent)
        .filter(
            models.LivSowTeamContent.team_slug == slug,
            models.LivSowTeamContent.season == LIVSOW_SEASON,
        )
        .first()
    )

    return {
        "slug": slug,
        "name": team["name"],
        "rank": team.get("rank"),
        "total": team.get("total"),
        "players": players,
        "weeks": data.get("weeks", []),
        "transactions": team_txns,
        "sheet_url": data.get("sheet_url"),
        "captain_name": captain_name,
        "content": {
            "motto": content.motto if content else None,
            "about": content.about if content else None,
            "announcement": content.announcement if content else None,
            "logo_url": content.logo_url if content else None,
            "updated_by": content.updated_by if content else None,
            "updated_at": content.updated_at if content else None,
        },
    }


def _is_team_captain_or_admin(
    db: Session,
    slug: str,
    user: models.PlayerProfile,
    *,
    is_super_admin: bool,
) -> bool:
    """True if `user` is the captain of team `slug` (by profile-id match) or an admin."""
    if is_super_admin:
        return True
    data = get_livsow_leaderboard()
    team = next((t for t in data.get("teams", []) if _livsow_slugify(t["name"]) == slug), None)
    if team is None:
        return False
    captain_name = next((p["name"] for p in team.get("players", []) if p.get("role") == "Captain"), None)
    if not captain_name:
        return False
    profile_rows = db.query(models.PlayerProfile.id, models.PlayerProfile.name).all()
    by_lower = {(name or "").lower(): pid for pid, name in profile_rows}
    return _match_profile_id(captain_name, by_lower) == user.id


class TeamContentUpdate(BaseModel):
    motto: str | None = Field(None, max_length=120)
    about: str | None = Field(None, max_length=2000)
    announcement: str | None = Field(None, max_length=500)
    logo_url: str | None = Field(None, max_length=600)


@router.get("/livsow/teams/{slug}/can-edit")
def can_edit_livsow_team(
    slug: str,
    current_user: models.PlayerProfile = Depends(get_current_user),
    auth0_user: dict[str, Any] = Depends(get_current_auth0_user),
    db: Session = Depends(get_db),
) -> Any:
    """Whether the logged-in user may edit this team's page (captain or admin)."""
    return {
        "can_edit": _is_team_captain_or_admin(
            db,
            slug,
            current_user,
            is_super_admin=is_admin_role(admin_role(db, auth0_user)),
        )
    }


@router.put("/livsow/teams/{slug}/content")
def update_livsow_team_content(
    slug: str,
    body: TeamContentUpdate,
    current_user: models.PlayerProfile = Depends(get_current_user),
    auth0_user: dict[str, Any] = Depends(get_current_auth0_user),
    db: Session = Depends(get_db),
) -> Any:
    """Captain-only (or admin) update of a team's franchise-page content."""
    if not _is_team_captain_or_admin(
        db,
        slug,
        current_user,
        is_super_admin=is_admin_role(admin_role(db, auth0_user)),
    ):
        raise HTTPException(status_code=403, detail="Only this team's captain can edit its page")

    def _clean(v: str | None) -> str | None:
        v = (v or "").strip()
        return v or None

    content = (
        db.query(models.LivSowTeamContent)
        .filter(
            models.LivSowTeamContent.team_slug == slug,
            models.LivSowTeamContent.season == LIVSOW_SEASON,
        )
        .first()
    )
    if content is None:
        content = models.LivSowTeamContent(team_slug=slug, season=LIVSOW_SEASON)
        db.add(content)
    content.motto = _clean(body.motto)
    content.about = _clean(body.about)
    content.announcement = _clean(body.announcement)
    content.logo_url = _clean(body.logo_url)
    content.updated_by = current_user.name
    content.updated_at = utc_now().isoformat()
    db.commit()
    return {
        "motto": content.motto,
        "about": content.about,
        "announcement": content.announcement,
        "logo_url": content.logo_url,
        "updated_by": content.updated_by,
        "updated_at": content.updated_at,
    }


# Starter content seeded for each franchise so pages aren't empty — captains
# overwrite via the edit module. Keyed by slug.
_STARTER_CONTENT = {
    "high-beta": {
        "motto": "High risk, higher reward.",
        "about": "High Beta plays for the swing — aggressive lines, big numbers, no apologies. "
        "When it clicks, nobody touches us. Captain, make this your own.",
    },
    "saks-smash": {
        "motto": "Smash first, ask questions never.",
        "about": "Saks' Smash brings the heat off every tee. Net eagles encouraged. "
        "Captain, tell the league who we are.",
    },
    "knudsen-s-ironheads": {
        "motto": "Forged, not fragile.",
        "about": "Knudsen's Ironheads grind it out — steady, stubborn, and tough to put away. "
        "Captain, edit this with the team's story.",
    },
    "ripper-golf-club": {
        "motto": "Send it.",
        "about": "Ripper Golf Club doesn't lay up. Driver everywhere, fun always. Captain, customize the page.",
    },
    "vice-grips": {
        "motto": "We don't let go.",
        "about": "Vice Grips clamp down and don't quit — pressure golf is our golf. Captain, make this page yours.",
    },
    "sutorius-aces": {
        "motto": "Always have an ace up the sleeve.",
        "about": "Sutorius' Aces play it smart and finish strong. Captain, write the team's intro here.",
    },
}


@router.post("/livsow/teams/seed-starters", dependencies=[Depends(require_admin)])
def seed_livsow_team_starters(db: Session = Depends(get_db)) -> Any:
    """Seed starter content for any franchise that has none. Admin-only,
    idempotent — teams a captain has already edited are left untouched."""
    data = get_livsow_leaderboard()
    seeded = []
    for team in data.get("teams", []):
        slug = _livsow_slugify(team["name"])
        starter = _STARTER_CONTENT.get(slug)
        if not starter:
            continue
        existing = (
            db.query(models.LivSowTeamContent)
            .filter(
                models.LivSowTeamContent.team_slug == slug,
                models.LivSowTeamContent.season == LIVSOW_SEASON,
            )
            .first()
        )
        if existing:
            continue
        db.add(
            models.LivSowTeamContent(
                team_slug=slug,
                season=LIVSOW_SEASON,
                motto=starter["motto"],
                about=starter["about"],
                updated_by="(starter — edit me)",
                updated_at=utc_now().isoformat(),
            )
        )
        seeded.append(slug)
    db.commit()
    return {"seeded": seeded, "count": len(seeded)}


# Official franchise crests (from the WSOW power-rankings reveal), served
# as static files by the frontend. Keyed by slug.
_OFFICIAL_LOGOS = {
    "high-beta": "/livsow-logos/high-beta.png",
    "saks-smash": "/livsow-logos/saks-smash.png",
    "knudsen-s-ironheads": "/livsow-logos/knudsen-s-ironheads.png",
    "ripper-golf-club": "/livsow-logos/ripper-golf-club.png",
    "vice-grips": "/livsow-logos/vice-grips.png",
    "sutorius-aces": "/livsow-logos/sutorius-aces.png",
}


@router.post("/livsow/teams/set-official-logos", dependencies=[Depends(require_admin)])
def set_official_team_logos(db: Session = Depends(get_db)) -> Any:
    """Set each franchise's official crest as its logo. Admin-only. Upserts
    the content row and touches only logo_url — captain motto/about/
    announcement are preserved."""
    updated = []
    for slug, url in _OFFICIAL_LOGOS.items():
        content = (
            db.query(models.LivSowTeamContent)
            .filter(
                models.LivSowTeamContent.team_slug == slug,
                models.LivSowTeamContent.season == LIVSOW_SEASON,
            )
            .first()
        )
        if content is None:
            content = models.LivSowTeamContent(team_slug=slug, season=LIVSOW_SEASON)
            db.add(content)
        content.logo_url = url
        content.updated_at = utc_now().isoformat()
        updated.append(slug)
    db.commit()
    return {"updated": updated, "count": len(updated)}


@router.post("/livsow/snapshot", dependencies=[Depends(require_admin_or_job_token)])
def post_livsow_snapshot(force: bool = Query(False), db: Session = Depends(get_db)) -> Any:
    """Run the roster snapshot/diff check now. Called by the daily cron and
    available for manual triggering. Idempotent and guarded — safe to call
    repeatedly. ?force=true bypasses the debounce and circuit breaker."""
    data = get_livsow_leaderboard(force_refresh=True)
    return check_and_record_snapshot(db, data, force=force)


@router.delete("/livsow/transactions/{transaction_id}", dependencies=[Depends(require_admin)])
def delete_livsow_transaction(transaction_id: int, db: Session = Depends(get_db)) -> Any:
    """Soft-delete a transaction (admin escape hatch for sheet-edit noise)."""
    t = db.query(models.LivSowTransaction).filter(models.LivSowTransaction.id == transaction_id).first()
    if t is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    t.deleted = True
    db.commit()
    return {"success": True, "id": transaction_id}


@router.get("/rounds", response_model=list[UnifiedRoundResponse])
def get_unified_rounds(
    limit: int = Query(100, ge=1, le=1000, description="Maximum number of rounds"),
    offset: int = Query(0, ge=0, description="Number of rounds to skip"),
    db: Session = Depends(get_db),
) -> Any:
    """Get all rounds from all data sources.

    Returns rounds sorted by date (most recent first).
    Data is deduplicated - if the same round appears in multiple sources,
    only one copy is returned.
    """
    service = get_unified_data_service(db=db)
    rounds = shown_rounds(service)

    return [
        UnifiedRoundResponse(
            date=r.date,
            date_sortable=r.date_sortable,
            group=r.group,
            member=r.member,
            score=r.score,
            location=r.location,
            duration=r.duration,
            source=r.source,
            game_id=r.game_id,
            score_eligible=r.score_eligible,
            detail_coverage=r.detail_coverage,
            participant_id=r.participant_id,
        )
        for r in rounds[offset : offset + limit]
    ]


@router.get("/rounds/by-date/{date}", response_model=list[UnifiedRoundResponse])
def get_rounds_by_date(
    date: str,
    db: Session = Depends(get_db),
) -> Any:
    """Get all rounds for a specific date.

    Args:
        date: Date in DD-Mon format (e.g., "27-Jan")
    """
    service = get_unified_data_service(db=db)
    rounds = service.get_rounds_by_date(date)

    return [
        UnifiedRoundResponse(
            date=r.date,
            date_sortable=r.date_sortable,
            group=r.group,
            member=r.member,
            score=r.score,
            location=r.location,
            duration=r.duration,
            source=r.source,
            game_id=r.game_id,
            score_eligible=r.score_eligible,
            detail_coverage=r.detail_coverage,
            participant_id=r.participant_id,
        )
        for r in rounds
    ]


@router.get("/player/{member_name}", response_model=list[UnifiedRoundResponse])
def get_player_history(
    member_name: str,
    db: Session = Depends(get_db),
) -> Any:
    """Get all rounds for a specific player.

    Args:
        member_name: Player name (case-insensitive match)
    """
    service = get_unified_data_service(db=db)
    rounds = service.get_player_history(member_name)

    return [
        UnifiedRoundResponse(
            date=r.date,
            date_sortable=r.date_sortable,
            group=r.group,
            member=r.member,
            score=r.score,
            location=r.location,
            duration=r.duration,
            source=r.source,
            game_id=r.game_id,
            score_eligible=r.score_eligible,
            detail_coverage=r.detail_coverage,
            participant_id=r.participant_id,
        )
        for r in rounds
    ]


@router.get("/player/{member_name}/stats")
def get_player_stats(
    member_name: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Get aggregated stats for a specific player.

    Args:
        member_name: Player name (case-insensitive match)
    """
    service = get_unified_data_service(db=db)
    rounds = service.get_player_history(member_name)

    if not rounds:
        return {
            "member": member_name,
            "found": False,
            "message": "Player not found in any data source",
        }

    scored = [r for r in rounds if r.score_eligible and r.score is not None]
    total_quarters = sum(r.score for r in scored)
    round_count = len(scored)
    best = max((r.score for r in scored), default=None)
    worst = min((r.score for r in scored), default=None)
    sources = list(set(r.source for r in rounds))

    # Recent form (last 5 rounds)
    recent = scored[:5]
    recent_total = sum(r.score for r in recent)

    return {
        "member": rounds[0].member,  # Use actual casing from data
        "found": True,
        "total_quarters": total_quarters,
        "rounds_played": round_count,
        "known_participation_count": len(rounds),
        "incomplete_round_count": len(rounds) - round_count,
        "average_per_round": (round(total_quarters / round_count, 1) if round_count else None),
        "best_round": best,
        "worst_round": worst,
        "sources": sources,
        "recent_form": {
            "rounds": len(recent),
            "total": recent_total,
            "average": round(recent_total / len(recent), 1) if recent else None,
        },
        "first_round_date": rounds[-1].date if rounds else None,
        "last_round_date": rounds[0].date if rounds else None,
    }


@router.get("/status", response_model=DataStatusResponse)
def get_data_status(db: Session = Depends(get_db)) -> Any:
    """Get status of all data sources.

    Returns availability and record counts for each source,
    plus totals before and after deduplication.
    """
    service = get_unified_data_service(db=db)
    status = service.get_data_sources_status()

    return DataStatusResponse(
        primary_sheet=DataSourceStatus(
            available=status["primary_sheet"]["available"],
            record_count=status["primary_sheet"]["record_count"],
            id=status["primary_sheet"].get("id"),
            error=status["primary_sheet"].get("error"),
        ),
        writable_sheet=DataSourceStatus(
            available=status["writable_sheet"]["available"],
            record_count=status["writable_sheet"]["record_count"],
            id=status["writable_sheet"].get("id"),
            error=status["writable_sheet"].get("error"),
        ),
        database=DataSourceStatus(
            available=status["database"]["available"],
            record_count=status["database"]["record_count"],
            error=status["database"].get("error"),
        ),
        unified_total=status["unified_total"],
        deduplicated_total=status["deduplicated_total"],
    )


@router.post("/sync-sheets", dependencies=[Depends(require_admin)])
def sync_sheets_to_db(db: Session = Depends(get_db)) -> Any:
    """Refresh through the complete-snapshot boundary, never cache replacement."""
    from ..services.historical_import import ensure_historical_rounds
    from ..services.spreadsheet_sync_service import refresh_round_history

    health = refresh_round_history(db)
    try:
        ensure_historical_rounds(db)
    except Exception:
        logger.warning("Historical rounds were not loaded", exc_info=True)
    return health
