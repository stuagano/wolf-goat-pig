from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.ext.mutable import MutableDict
from sqlalchemy.orm import relationship
from sqlalchemy.types import JSON

from .database import Base


# Helper function to get correct UUID column type based on database
def get_uuid_column():
    """Return appropriate UUID column type for the current database.

    Note: We use String for all databases to store UUIDs as VARCHAR strings.
    This is compatible with the application code that generates UUIDs using
    str(uuid.uuid4()) and prevents SQLAlchemy from adding ::UUID casts in
    PostgreSQL queries which would cause type mismatch errors.
    """
    # Always use String to avoid UUID type casting issues in PostgreSQL
    return String


class Rule(Base):
    __tablename__ = "rules"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, index=True)
    description = Column(String)


# Enhanced Course model for proper course management
class Course(Base):
    __tablename__ = "courses"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True)
    description = Column(String, nullable=True)
    total_par = Column(Integer)
    total_yards = Column(Integer)
    course_rating = Column(Float, nullable=True)
    slope_rating = Column(Float, nullable=True)
    created_at = Column(String)
    updated_at = Column(String)

    # Relationship to holes
    holes = relationship(
        "Hole",
        back_populates="course",
        cascade="all, delete-orphan",
        order_by="Hole.hole_number",
    )

    def get_hole(self, hole_number: int):
        """Get a specific hole by its number (1-18)"""
        for hole in self.holes:
            if hole.hole_number == hole_number:
                return hole
        return None

    def get_hole_par(self, hole_number: int) -> int:
        """Get the par for a specific hole"""
        hole = self.get_hole(hole_number)
        return hole.par if hole else 0

    def get_hole_handicap(self, hole_number: int) -> int:
        """Get the handicap index (stroke index) for a specific hole"""
        hole = self.get_hole(hole_number)
        return hole.handicap if hole else 0

    def get_hole_yards(self, hole_number: int, tee_box: str = "regular") -> int:
        """Get the yardage for a specific hole from a specific tee box"""
        hole = self.get_hole(hole_number)
        if hole and hole.tee_box == tee_box:
            return hole.yards
        return 0

    def get_holes_by_handicap_range(self, min_handicap: int, max_handicap: int):
        """Get all holes within a handicap range (for Creecher calculations)"""
        return [h for h in self.holes if min_handicap <= h.handicap <= max_handicap]


class Hole(Base):
    """
    Hole model representing individual holes in a golf course.
    Each hole has a par, yardage, and handicap index (stroke index 1-18).
    The handicap index determines the order of difficulty for handicap calculations.
    """

    __tablename__ = "holes"
    id = Column(Integer, primary_key=True, index=True)
    course_id = Column(Integer, ForeignKey("courses.id"), index=True)
    hole_number = Column(Integer)  # 1-18
    par = Column(Integer)  # Typically 3, 4, or 5 (can be 6)
    yards = Column(Integer)  # Distance in yards
    handicap = Column(Integer)  # Stroke index (1-18, where 1 is hardest)
    description = Column(String, nullable=True)  # Hole name or description
    tee_box = Column(String, default="regular")  # regular, championship, forward, etc.

    # Relationship back to course
    course = relationship("Course", back_populates="holes")


class HoleOrder(Base):
    """Hitting order for a specific hole.

    Written on game setup and correctable any time during the round.
    Last-write-wins per (game_id, hole_number).
    """

    __tablename__ = "hole_orders"
    __table_args__ = (UniqueConstraint("game_id", "hole_number", name="uq_hole_orders_game_hole"),)
    id = Column(Integer, primary_key=True, index=True)
    game_id = Column(get_uuid_column(), index=True, nullable=False)
    hole_number = Column(Integer, nullable=False)
    hitting_order = Column(JSON, nullable=False)  # ordered list of player_ids
    captain_id = Column(String, nullable=True)  # hitting_order[0]
    recorded_at = Column(String, nullable=False)


class HoleLog(Base):
    """Narrative log of a hole — betting arc, play context, and resolution.

    Stores the full structured story as JSON plus a few extracted columns
    for efficient querying (who won, how much, carry-over box).
    """

    __tablename__ = "hole_logs"
    __table_args__ = (UniqueConstraint("game_id", "hole_number", name="uq_hole_logs_game_hole"),)
    id = Column(Integer, primary_key=True, index=True)
    game_id = Column(get_uuid_column(), index=True, nullable=False)
    hole_number = Column(Integer, nullable=False)
    log_data = Column(JSON, nullable=False)
    recorded_at = Column(String, nullable=False)


class HoleEvent(Base):
    """Per-player-per-hole score and quarters log.

    score and quarters are independently updatable — correcting one does not
    force re-entry of the other. The zero-sum invariant (SUM(quarters) == 0
    per hole) is checked at game finalization.
    """

    __tablename__ = "hole_events"
    __table_args__ = (
        UniqueConstraint("game_id", "hole_number", "player_id", name="uq_hole_events_game_hole_player"),
        Index("ix_hole_events_game_id", "game_id"),
    )
    id = Column(Integer, primary_key=True, index=True)
    game_id = Column(get_uuid_column(), nullable=False)
    hole_number = Column(Integer, nullable=False)
    player_id = Column(String, nullable=False)
    score = Column(Integer, nullable=True)  # gross score — null until entered
    quarters = Column(Float, nullable=False, default=0)  # quarters won (+) or lost (-)
    recorded_at = Column(String, nullable=False)


# For MVP: store the entire game state as a JSON blob
# Updated to support multiple active games with unique game_id
class GameStateModel(Base):
    __tablename__ = "game_state"
    id = Column(Integer, primary_key=True, index=True)
    game_id = Column(get_uuid_column(), unique=True, index=True)  # Unique identifier for each game
    join_code = Column(String, unique=True, index=True, nullable=True)  # 6-char code for joining
    creator_user_id = Column(String, nullable=True)  # Auth0 user ID of game creator
    game_status = Column(String, default="setup")  # setup, in_progress, completed
    revision = Column(Integer, nullable=False, default=0, server_default="0")
    # MutableDict so in-place TOP-LEVEL mutations (game.state["x"] = ...) auto-mark
    # the column dirty — removes the silent-persistence footgun that previously
    # required a manual flag_modified on every write. NOTE: only top-level key
    # changes are tracked; NESTED mutation (state["players"][i]["x"] = ...) is NOT,
    # so nested writes must reassign the top-level key (state["players"] = new_list).
    state = Column(MutableDict.as_mutable(JSON))
    scorecard_image = Column(Text, nullable=True)  # downscaled JPEG as base64/data-URL for later per-hole backfill
    created_at = Column(String)
    updated_at = Column(String)


# Track authenticated players in games
class GamePlayer(Base):
    __tablename__ = "game_players"
    __table_args__ = (
        Index("ix_game_players_game_slot", "game_id", "player_slot_id"),
        Index("ix_game_players_game_user", "game_id", "user_id"),
    )
    id = Column(Integer, primary_key=True, index=True)
    game_id = Column(get_uuid_column(), index=True)  # References GameStateModel.game_id
    player_slot_id = Column(String)  # e.g., "p1", "p2", "p3", "p4"
    user_id = Column(String, nullable=True)  # Auth0 user ID
    player_profile_id = Column(Integer, nullable=True)  # References PlayerProfile.id
    player_name = Column(String)  # Display name
    handicap = Column(Float, nullable=False, default=18.0)  # Handicap index (0-54)
    tee_order = Column(Integer, nullable=True)  # Playing order: 0, 1, 2, 3 (first to tee, etc.)
    join_status = Column(String, default="pending")  # pending, joined, ready
    joined_at = Column(String, nullable=True)
    created_at = Column(String)


# SimulationResult model removed - simulation mode deprecated


# Player Profile Management
class PlayerProfile(Base):
    __tablename__ = "player_profiles"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True)
    legacy_name = Column(String, nullable=True, index=True)  # Name in legacy tee sheet system (thousand-cranes.com)
    email = Column(String, nullable=True, unique=True, index=True)  # Email for notifications
    handicap = Column(Float, default=18.0)
    ghin_id = Column(String, nullable=True, unique=True, index=True)  # GHIN ID for handicap lookup
    ghin_last_updated = Column(String, nullable=True)  # When GHIN data was last synced
    # Provenance of `handicap`: None/"default" = the 18.0 placeholder (unknown/
    # pending), "ghin" = authoritative GHIN-synced value, "manual" = user/admin
    # entered. Lets the UI show "pending" instead of a fake 18.0. See issue #320.
    handicap_source = Column(String, nullable=True)
    # ISO timestamp when the first-login welcome email was accepted by the
    # provider. Null = never (successfully) sent, so a retry is safe. See #318.
    welcome_email_sent_at = Column(String, nullable=True)
    avatar_url = Column(String, nullable=True)
    avatar_image = Column(Text, nullable=True)  # uploaded avatar, downscaled JPEG as base64
    created_at = Column(String)
    updated_at = Column(String, nullable=True)
    last_played = Column(String, nullable=True)
    preferences = Column(
        JSON,
        default=lambda: {
            "ai_difficulty": "medium",
            "preferred_game_modes": ["wolf_goat_pig"],
            "preferred_player_count": 4,
            "betting_style": "conservative",
            "display_hints": True,
        },
    )
    is_active = Column(Integer, default=1)  # SQLite uses integers for booleans
    is_ai = Column(Integer, default=0)
    # In-app admin grant (in addition to the SUPER_ADMIN_EMAILS env floor).
    # Only honored on an active profile uniquely linked to the login's Auth0 ID.
    admin_granted = Column("is_admin", Integer, default=0, server_default="0", nullable=False)
    admin_granted_by = Column(String, nullable=True)  # email of the granting admin
    admin_granted_at = Column(String, nullable=True)  # ISO timestamp
    # In-app commissioner grant. Same storage convention as admin: INTEGER flag
    # mapped from commissioner_granted onto column is_commissioner.
    commissioner_granted = Column("is_commissioner", Integer, default=0, server_default="0", nullable=False)
    commissioner_granted_by = Column(String, nullable=True)  # email of the granting admin
    commissioner_granted_at = Column(String, nullable=True)  # ISO timestamp
    venmo_handle = Column(String, nullable=True)  # e.g. "@stuart-gano"
    foretees_username = Column(String, nullable=True)
    foretees_password_encrypted = Column(String, nullable=True)
    playing_style = Column(String, nullable=True)
    description = Column(String, nullable=True)
    personality_traits = Column(JSON, nullable=True)
    strengths = Column(JSON, nullable=True)
    weaknesses = Column(JSON, nullable=True)

    @property
    def has_avatar_image(self) -> bool:
        # Uploaded photo: DB base64 blob, inline data: URL, or GCS marker.
        if self.avatar_image:
            return True
        url = self.avatar_url or ""
        return url.startswith("gcs:") or url.startswith("data:image/")


class PlayerStatistics(Base):
    __tablename__ = "player_statistics"
    id = Column(Integer, primary_key=True, index=True)
    player_id = Column(Integer, index=True)  # References PlayerProfile.id
    games_played = Column(Integer, default=0)
    games_won = Column(Integer, default=0)
    total_earnings = Column(Float, default=0.0)
    holes_played = Column(Integer, default=0)
    holes_won = Column(Integer, default=0)
    avg_earnings_per_hole = Column(Float, default=0.0)
    betting_success_rate = Column(Float, default=0.0)
    successful_bets = Column(Integer, default=0)
    total_bets = Column(Integer, default=0)
    partnership_success_rate = Column(Float, default=0.0)
    partnerships_formed = Column(Integer, default=0)
    partnerships_won = Column(Integer, default=0)
    solo_attempts = Column(Integer, default=0)
    solo_wins = Column(Integer, default=0)
    # Special event tracking
    ping_pong_count = Column(Integer, default=0)  # Total ping pong events initiated
    ping_pong_wins = Column(Integer, default=0)  # Wins when ping ponged
    invisible_aardvark_appearances = Column(Integer, default=0)  # Times in invisible aardvark role
    invisible_aardvark_wins = Column(Integer, default=0)  # Wins when in invisible aardvark role
    # Specific solo type tracking
    duncan_attempts = Column(Integer, default=0)  # Captain went solo (The Duncan)
    duncan_wins = Column(Integer, default=0)
    tunkarri_attempts = Column(Integer, default=0)  # Aardvark went solo (The Tunkarri)
    tunkarri_wins = Column(Integer, default=0)
    big_dick_attempts = Column(Integer, default=0)  # 18th hole solo by points leader
    big_dick_wins = Column(Integer, default=0)
    # Score performance tracking (eagles, birdies, pars, etc.)
    eagles = Column(Integer, default=0)  # 2 or more under par
    birdies = Column(Integer, default=0)  # 1 under par
    pars = Column(Integer, default=0)  # Equal to par
    bogeys = Column(Integer, default=0)  # 1 over par
    double_bogeys = Column(Integer, default=0)  # 2 over par
    worse_than_double = Column(Integer, default=0)  # 3+ over par
    # Streak tracking
    current_win_streak = Column(Integer, default=0)  # Current consecutive wins
    current_loss_streak = Column(Integer, default=0)  # Current consecutive losses
    best_win_streak = Column(Integer, default=0)  # Best ever win streak
    worst_loss_streak = Column(Integer, default=0)  # Worst ever loss streak
    # Role tracking
    times_as_wolf = Column(Integer, default=0)
    times_as_goat = Column(Integer, default=0)
    times_as_pig = Column(Integer, default=0)
    times_as_aardvark = Column(Integer, default=0)
    favorite_game_mode = Column(String, default="wolf_goat_pig")
    preferred_player_count = Column(Integer, default=4)
    best_hole_performance = Column(JSON, default=list)  # Track best performing holes
    worst_hole_performance = Column(JSON, default=list)  # Track challenging holes
    performance_trends = Column(JSON, default=list)  # Historical performance data
    head_to_head_records = Column(JSON, default=dict)  # Track records vs other players
    last_updated = Column(String)


class GameRecord(Base):
    __tablename__ = "game_records"
    id = Column(Integer, primary_key=True, index=True)
    game_id = Column(get_uuid_column(), unique=True, index=True)
    course_name = Column(String)
    game_mode = Column(String, default="wolf_goat_pig")
    player_count = Column(Integer)
    total_holes_played = Column(Integer, nullable=True)
    played_on = Column(Date, nullable=True)
    raw_date = Column(String, nullable=True)
    group = Column(String, nullable=True)
    detail_coverage = Column(String, nullable=True)
    roster_complete = Column(Boolean, nullable=True)
    score_eligible = Column(Boolean, nullable=True)
    is_retracted = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    accepted_revision = Column(Integer, nullable=False, default=0, server_default="0")
    game_duration_minutes = Column(Integer, nullable=True)
    created_at = Column(String)
    completed_at = Column(String, nullable=True)
    game_settings = Column(JSON, default=dict)  # Store game configuration
    final_scores = Column(JSON, default=dict)  # Final leaderboard


class GamePlayerResult(Base):
    __tablename__ = "game_player_results"
    __table_args__ = (UniqueConstraint("game_record_id", "participant_id", name="uq_game_result_participant"),)
    id = Column(Integer, primary_key=True, index=True)
    participant_id = Column(String, nullable=True)  # staged for existing rows until offline accounting
    is_retracted = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    game_record_id = Column(Integer, index=True)  # References GameRecord.id
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    player_name = Column(String)  # Denormalized for easier querying
    final_position = Column(Integer)  # 1st, 2nd, 3rd, etc.
    total_earnings = Column(Float, nullable=True)
    holes_won = Column(Integer, nullable=True)
    successful_bets = Column(Integer, nullable=True)
    total_bets = Column(Integer, nullable=True)
    partnerships_formed = Column(Integer, nullable=True)
    partnerships_won = Column(Integer, nullable=True)
    solo_attempts = Column(Integer, nullable=True)
    solo_wins = Column(Integer, nullable=True)
    # Detail-derived metrics remain unknown for totals-only evidence.
    ping_pongs = Column(Integer, nullable=True)
    ping_pongs_won = Column(Integer, nullable=True)
    invisible_aardvark_holes = Column(Integer, nullable=True)
    invisible_aardvark_holes_won = Column(Integer, nullable=True)
    duncan_attempts = Column(Integer, nullable=True)
    duncan_wins = Column(Integer, nullable=True)
    tunkarri_attempts = Column(Integer, nullable=True)
    tunkarri_wins = Column(Integer, nullable=True)
    big_dick_attempts = Column(Integer, nullable=True)
    big_dick_wins = Column(Integer, nullable=True)
    hole_scores = Column(JSON, nullable=True)  # Per-hole score data for this player
    betting_history = Column(JSON, nullable=True)  # Betting events for this player
    performance_metrics = Column(JSON, nullable=True)  # Computed performance data
    created_at = Column(String, nullable=True)  # When the result was recorded


class PendingSheetSync(Base):
    """Queue of app-recorded rounds waiting to be written to Google Sheets.

    The background processor drains this queue, deduplicates against
    legacy_rounds, and writes new/updated rounds to the sheet.
    """

    __tablename__ = "pending_sheet_syncs"
    id = Column(Integer, primary_key=True, index=True)
    game_id = Column(String, nullable=True)
    source_round_token = Column(String, nullable=True)
    source_scope = Column(String, nullable=True)
    operation_key = Column(String, nullable=True)
    expected_revision = Column(Integer, nullable=True)
    expected_epoch = Column(Integer, nullable=True)
    expected_source_version = Column(String, nullable=True)
    payload_fingerprint = Column(String, nullable=True)
    contract_fingerprint = Column(String, nullable=True)
    payload = Column(JSON, nullable=True)
    lease_owner = Column(String, nullable=True)
    lease_expires_at = Column(String, nullable=True)
    claim_generation = Column(Integer, nullable=True)
    prewrite = Column(JSON, nullable=True)
    provider_receipt = Column(JSON, nullable=True)
    verified_readback = Column(JSON, nullable=True)
    __table_args__ = (Index("uq_sheet_sync_operation", "operation_key", unique=True),)
    date = Column(String, index=True)  # YYYY-MM-DD
    group = Column(String)  # "A"-"D"
    location = Column(String)
    duration = Column(String, nullable=True)
    # {player_name: total_quarters} — app sums per-hole scores before enqueueing
    player_scores = Column(JSON)
    status = Column(String, default="pending", index=True)
    # "new" | "update" | "duplicate" | null (unprocessed)
    dedup_action = Column(String, nullable=True)
    created_at = Column(String)
    processed_at = Column(String, nullable=True)
    error = Column(String, nullable=True)


class LegacyRound(Base):
    """Historical round data synced from Google Sheets."""

    __tablename__ = "legacy_rounds"
    __table_args__ = (
        Index("ix_legacy_rounds_date_group_member", "date", "group", "member"),
        # One member-posted round per (member, date). Partial index: only member
        # self-posts are constrained; sheet rows can legitimately repeat.
        Index(
            "ux_member_round_per_day",
            "member",
            "date",
            unique=True,
            sqlite_where=text("source = 'member'"),
            postgresql_where=text("source = 'member'"),
        ),
    )
    id = Column(Integer, primary_key=True, index=True)
    game_id = Column(String, nullable=True)
    participant_id = Column(String, nullable=True)
    date = Column(String, index=True)  # e.g. "2026-04-06"
    group = Column(String)  # e.g. "A"
    member = Column(String, index=True)  # e.g. "Stuart Gano"
    score = Column(Integer)  # quarters won/lost
    location = Column(String)  # course name
    duration = Column(String, nullable=True)  # e.g. "02:15:00"
    source = Column(String, default="sheet")  # "primary_sheet" | "writable_sheet" | "member"
    synced_at = Column(String)  # ISO timestamp of last sync
    hole_scores = Column(JSON, default=dict)  # Hole-by-hole scores
    betting_history = Column(JSON, default=list)  # Detailed betting decisions
    performance_metrics = Column(JSON, default=dict)  # Advanced metrics
    created_at = Column(String)
    # Member results, including historical peer attestation (sheet/db rows
    # default to "attested" so existing reads are unchanged).
    player_profile_id = Column(Integer, ForeignKey("player_profiles.id"), nullable=True)
    submitted_by_profile_id = Column(Integer, ForeignKey("player_profiles.id"), nullable=True)
    status = Column(String(16), nullable=False, default="attested", server_default="attested")
    attested_by_profile_id = Column(Integer, ForeignKey("player_profiles.id"), nullable=True)
    attested_at = Column(DateTime, nullable=True)
    foursome = Column(JSON, nullable=True)  # canonical roster names eligible to attest


class RoundComment(Base):
    """A note on a historical foursome, keyed the same way the season rounds list is.

    Sheet rounds have no GameRecord id, so the identity is date + group + location.
    """

    __tablename__ = "round_comments"
    __table_args__ = (Index("ix_round_comments_round", "round_date", "round_group", "location"),)
    id = Column(Integer, primary_key=True, index=True)
    game_id = Column(String, nullable=True)
    round_date = Column(String, nullable=False)  # YYYY-MM-DD
    round_group = Column(String, nullable=False)
    location = Column(String, nullable=False, default="")
    author_profile_id = Column(Integer, ForeignKey("player_profiles.id"), nullable=False, index=True)
    body = Column(Text, nullable=False)
    created_at = Column(String, nullable=False)


class RoundReaction(Base):
    """One player's emoji on a round or on one comment. Tap again to take it off.

    A null comment_id is a reaction on the round itself. The unique key uses
    COALESCE so Postgres treats those the same as SQLite (NULL is not distinct).
    """

    __tablename__ = "round_reactions"
    __table_args__ = (
        Index(
            "uq_round_reactions_player_emoji",
            "round_date",
            "round_group",
            "location",
            text("COALESCE(comment_id, 0)"),
            "profile_id",
            "emoji",
            unique=True,
        ),
        Index("ix_round_reactions_round", "round_date", "round_group", "location"),
    )
    id = Column(Integer, primary_key=True, index=True)
    game_id = Column(String, nullable=True)
    round_date = Column(String, nullable=False)
    round_group = Column(String, nullable=False)
    location = Column(String, nullable=False, default="")
    comment_id = Column(Integer, ForeignKey("round_comments.id"), nullable=True, index=True)
    profile_id = Column(Integer, ForeignKey("player_profiles.id"), nullable=False, index=True)
    emoji = Column(String, nullable=False)
    created_at = Column(String, nullable=False)


class PlayerAchievement(Base):
    __tablename__ = "player_achievements"
    id = Column(Integer, primary_key=True, index=True)
    player_profile_id = Column(Integer, index=True)
    achievement_type = Column(String)  # "first_win", "big_earner", "partnership_master", etc.
    achievement_name = Column(String)
    description = Column(String)
    earned_date = Column(String)
    game_record_id = Column(Integer, nullable=True)  # Game where achievement was earned
    achievement_data = Column(JSON, default=dict)  # Additional achievement details


# Daily Sign-up System Models
class DailySignup(Base):
    __tablename__ = "daily_signups"
    __table_args__ = (Index("ix_daily_signups_date_player", "date", "player_profile_id"),)
    id = Column(Integer, primary_key=True, index=True)
    date = Column(String, index=True)  # YYYY-MM-DD format
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    player_name = Column(String)  # Denormalized for easy querying
    signup_time = Column(String)  # ISO timestamp when they signed up
    preferred_start_time = Column(String, nullable=True)  # e.g., "4:30 PM", "morning", etc.
    notes = Column(String, nullable=True)  # Optional player notes
    status = Column(String, default="signed_up")  # signed_up, cancelled, played
    created_at = Column(String)
    updated_at = Column(String)
    # ISO timestamp when the signup confirmation email was accepted by the
    # provider. Null = not yet sent; used to avoid duplicate confirmations on
    # retried/duplicate signup requests. See issue #317.
    confirmation_email_sent_at = Column(String, nullable=True)
    # ISO timestamp when this signup was cancelled. Null for active rows and
    # for older cancelled rows recorded before this column existed.
    cancelled_at = Column(String, nullable=True)
    # 1 when this signup was written to the old tee sheet. Cancel and update
    # follow this flag, not the owner's current roster link, so clearing
    # legacy_name does not leave the old sheet row behind.
    legacy_mirrored = Column(Integer, nullable=False, default=0)


class PlayerAvailability(Base):
    __tablename__ = "player_availability"
    id = Column(Integer, primary_key=True, index=True)
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    day_of_week = Column(Integer)  # 0=Monday, 1=Tuesday, ..., 6=Sunday
    available_from_time = Column(String, nullable=True)  # e.g., "4:30 PM"
    available_to_time = Column(String, nullable=True)  # e.g., "8:00 PM"
    is_available = Column(Integer, default=1)  # 1=available, 0=not available
    notes = Column(String, nullable=True)  # e.g., "Only after work"
    created_at = Column(String)
    updated_at = Column(String)


class EmailPreferences(Base):
    __tablename__ = "email_preferences"
    id = Column(Integer, primary_key=True, index=True)
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    daily_signups_enabled = Column(Integer, default=1)  # Receive daily signup emails
    signup_confirmations_enabled = Column(Integer, default=1)  # When someone signs up
    same_day_signups_enabled = Column(Integer, default=0)  # Opt in to same-day signup alerts
    signup_reminders_enabled = Column(Integer, default=1)  # Reminders to sign up
    game_invitations_enabled = Column(Integer, default=1)  # Direct game invitations
    weekly_summary_enabled = Column(Integer, default=1)  # Weekly activity summary
    callout_list_enabled = Column(Integer, default=0)  # Opt in to "we're short for a game" callouts
    email_frequency = Column(String, default="daily")  # daily, weekly, monthly, never
    preferred_notification_time = Column(String, default="8:00 AM")  # When to send dailies
    created_at = Column(String)
    updated_at = Column(String)


class CalloutNotification(Base):
    """Audit + dedup log for headcount callouts.

    One row per (game_date, window) that actually fired, so the scheduler
    never double-calls the list within the same window (pre_pairing / morning_of).
    """

    __tablename__ = "callout_notifications"
    __table_args__ = (Index("ix_callout_notifications_date_window", "game_date", "callout_window"),)
    id = Column(Integer, primary_key=True, index=True)
    game_date = Column(String, index=True)  # YYYY-MM-DD the callout is for
    callout_window = Column(String)  # "pre_pairing" or "morning_of" (window is a reserved SQL word)
    signup_count = Column(Integer)  # Signups at the time the callout fired
    target = Column(Integer)  # Headcount we were filling up to (next foursome)
    shortfall = Column(Integer)  # How many more players were needed
    recipient_count = Column(Integer)  # How many opt-in players were emailed
    sent_at = Column(String)  # ISO timestamp


class WeeklyHighlightSend(Base):
    """Dedup log for the weekly league highlights email: one row per player per week,
    written after a successful send, so a retried job never emails anyone twice."""

    __tablename__ = "weekly_highlight_sends"
    __table_args__ = (UniqueConstraint("week_start", "player_profile_id", name="uq_weekly_highlight_week_player"),)
    id = Column(Integer, primary_key=True, index=True)
    week_start = Column(String, index=True)  # YYYY-MM-DD (Monday, Pacific) of the week covered
    player_profile_id = Column(Integer)  # References PlayerProfile.id
    sent_at = Column(String)  # ISO timestamp


class WeeklyRecapCommentary(Base):
    """Commissioner commentary for a weekly recap: one row per author per week."""

    __tablename__ = "weekly_recap_commentary"
    __table_args__ = (
        UniqueConstraint("week_start", "author_profile_id", name="uq_weekly_recap_commentary_week_author"),
    )
    id = Column(Integer, primary_key=True, index=True)
    week_start = Column(String, index=True)  # YYYY-MM-DD (Monday, Pacific) of the week covered
    author_profile_id = Column(Integer)  # References PlayerProfile.id
    body = Column("text", Text)  # Commentary shown in Monday's recap email
    created_at = Column(String)  # ISO timestamp
    updated_at = Column(String)  # ISO timestamp


class WeeklyRecapCommentaryPromptSend(Base):
    """Dedup log for the Sunday commentary prompt: one row per commissioner per week."""

    __tablename__ = "weekly_recap_commentary_prompt_sends"
    __table_args__ = (
        UniqueConstraint("week_start", "player_profile_id", name="uq_weekly_recap_commentary_prompt_week_player"),
    )
    id = Column(Integer, primary_key=True, index=True)
    week_start = Column(String, index=True)  # YYYY-MM-DD (Monday, Pacific) of the week covered
    player_profile_id = Column(Integer)  # References PlayerProfile.id
    sent_at = Column(String)  # ISO timestamp


class SignupReminderSend(Base):
    """Dedup log for the Thursday "Sunday's game" signup nudge: one row per player
    per game date, written after a successful send, so reruns never double-email."""

    __tablename__ = "signup_reminder_sends"
    __table_args__ = (UniqueConstraint("game_date", "player_profile_id", name="uq_signup_reminder_date_player"),)
    id = Column(Integer, primary_key=True, index=True)
    game_date = Column(String, index=True)  # YYYY-MM-DD Sunday the nudge was for
    player_profile_id = Column(Integer)  # References PlayerProfile.id
    sent_at = Column(String)  # ISO timestamp


class SameDaySignupNotification(Base):
    """Accepted same-day alerts, keyed by signup and recipient.

    Delivery locks the source signup and consults this ledger before sending.
    Provider acceptance and the ledger commit are not atomic.
    """

    __tablename__ = "same_day_signup_notifications"
    __table_args__ = (UniqueConstraint("signup_id", "recipient_profile_id", name="uq_same_day_signup_recipient"),)
    id = Column(Integer, primary_key=True, index=True)
    signup_id = Column(Integer, index=True)  # References DailySignup.id
    recipient_profile_id = Column(Integer)  # References PlayerProfile.id
    sent_at = Column(String)  # ISO timestamp


class DailyMessage(Base):
    __tablename__ = "daily_messages"
    id = Column(Integer, primary_key=True, index=True)
    date = Column(String, index=True)  # YYYY-MM-DD format
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    player_name = Column(String)  # Denormalized for easy querying
    message = Column(String)  # The actual message content
    message_time = Column(String)  # ISO timestamp when message was posted
    is_active = Column(Integer, default=1)  # 1=active, 0=deleted/hidden
    created_at = Column(String)
    updated_at = Column(String)


class DailyTeeTimes(Base):
    """The club's posted tee times for one day, as free text (e.g. "12:48 (1-4)").

    One row per date; any signed-in member can edit it and everyone sees it.
    """

    __tablename__ = "daily_tee_times"
    date = Column(String, primary_key=True)  # YYYY-MM-DD
    tee_times = Column(Text, nullable=False, default="")
    updated_by_profile_id = Column(Integer, ForeignKey("player_profiles.id"), nullable=True)
    updated_at = Column(String, nullable=False)


# GHIN Integration Models
class GHINScore(Base):
    __tablename__ = "ghin_scores"
    __table_args__ = (Index("ix_ghin_scores_player_date", "player_profile_id", "score_date"),)
    id = Column(Integer, primary_key=True, index=True)
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    ghin_id = Column(String, index=True)  # GHIN ID
    score_date = Column(String, index=True)  # Date the round was played (YYYY-MM-DD)
    course_name = Column(String)  # Name of the golf course
    tees = Column(String, nullable=True)  # Tee box played (e.g., "Blue", "Championship")
    score = Column(Integer)  # Total score for the round
    course_rating = Column(Float, nullable=True)  # Course rating for the tees played
    slope_rating = Column(Integer, nullable=True)  # Slope rating for the tees played
    differential = Column(Float, nullable=True)  # Score differential for handicap calculation
    posted = Column(Integer, default=1)  # Whether this score counts for handicap (1=yes, 0=no)
    handicap_index_at_time = Column(Float, nullable=True)  # Player's handicap when this score was posted
    synced_at = Column(String)  # When this score was synced from GHIN
    created_at = Column(String)
    updated_at = Column(String)


class GHINHandicapHistory(Base):
    __tablename__ = "ghin_handicap_history"
    id = Column(Integer, primary_key=True, index=True)
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    ghin_id = Column(String, index=True)  # GHIN ID
    effective_date = Column(String, index=True)  # Date this handicap became effective (YYYY-MM-DD)
    handicap_index = Column(Float)  # The handicap index value
    revision_reason = Column(String, nullable=True)  # Why the handicap changed
    scores_used_count = Column(Integer, nullable=True)  # Number of scores used in calculation
    synced_at = Column(String)  # When this record was synced from GHIN
    created_at = Column(String)


# Matchmaking Models
class MatchSuggestion(Base):
    __tablename__ = "match_suggestions"
    id = Column(Integer, primary_key=True, index=True)
    day_of_week = Column(Integer)  # 0=Monday, 6=Sunday
    suggested_date = Column(String, nullable=True)  # Specific date if scheduled
    overlap_start = Column(String)  # Start time of availability overlap
    overlap_end = Column(String)  # End time of availability overlap
    suggested_tee_time = Column(String)  # Recommended tee time
    match_quality_score = Column(Float)  # Quality score of the match
    status = Column(String, default="pending")  # pending, accepted, declined, expired
    notification_sent = Column(Boolean, default=False)
    notification_sent_at = Column(String, nullable=True)
    created_at = Column(String)
    expires_at = Column(String)  # When this suggestion expires


class MatchPlayer(Base):
    __tablename__ = "match_players"
    id = Column(Integer, primary_key=True, index=True)
    match_suggestion_id = Column(Integer, index=True)  # References MatchSuggestion.id
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    player_name = Column(String)
    player_email = Column(String)
    response = Column(String, nullable=True)  # accepted, declined, no_response
    responded_at = Column(String, nullable=True)
    created_at = Column(String)
    updated_at = Column(String, nullable=True)


# Achievement Badge System Models
class Badge(Base):
    __tablename__ = "badges"
    id = Column(Integer, primary_key=True, index=True)
    badge_id = Column(Integer, unique=True, index=True)  # Unique badge identifier
    name = Column(String, index=True)
    description = Column(String)
    category = Column(String, index=True)  # achievement, progression, seasonal, rare_event, collectible_series
    rarity = Column(String, index=True)  # common, rare, epic, legendary, mythic
    image_url = Column(String, nullable=True)  # Badge image path or URL
    emoji = Column(String, nullable=True)  # Emoji icon displayed when no image
    trigger_condition = Column(JSON)  # Logic for earning badge
    trigger_type = Column(String)  # one_time, career_milestone, series_completion, seasonal
    max_supply = Column(Integer, nullable=True)  # NULL = unlimited (for limited edition badges)
    current_supply = Column(Integer, default=0)  # How many players have earned this
    points_value = Column(Integer, default=0)  # Point value for gamification
    is_active = Column(Boolean, default=True)
    series_id = Column(Integer, nullable=True, index=True)  # References BadgeSeries.id
    tier = Column(Integer, nullable=True)  # For progression badges (0=Bronze, 1=Silver, etc.)
    created_at = Column(String)
    updated_at = Column(String, nullable=True)


class PlayerBadgeEarned(Base):
    __tablename__ = "player_badges_earned"
    id = Column(Integer, primary_key=True, index=True)
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    badge_id = Column(Integer, index=True)  # References Badge.id
    earned_at = Column(String, index=True)
    game_record_id = Column(Integer, nullable=True, index=True)  # Game where badge was earned
    serial_number = Column(Integer)  # Order earned (e.g., #47 of all players who earned this)
    showcase_position = Column(Integer, nullable=True)  # Position in player's badge showcase (1-6)
    is_favorited = Column(Boolean, default=False)
    created_at = Column(String)
    updated_at = Column(String, nullable=True)


class BadgeProgress(Base):
    __tablename__ = "badge_progress"
    id = Column(Integer, primary_key=True, index=True)
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    badge_id = Column(Integer, index=True)  # References Badge.id
    current_progress = Column(Integer, default=0)  # e.g., 7/10 solo wins
    target_progress = Column(Integer)  # 10
    progress_percentage = Column(Float, default=0.0)  # 70.0
    last_progress_date = Column(String, nullable=True)  # When progress was last updated
    progress_data = Column(JSON, default=dict)  # Additional tracking data (streaks, specific achievements)
    created_at = Column(String)
    updated_at = Column(String)


class BadgeSeries(Base):
    __tablename__ = "badge_series"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True)  # "Four Horsemen", "Course Conquerer"
    description = Column(String)
    category = Column(String)  # collectible, progression
    badge_count = Column(Integer)  # How many badges in series
    completion_badge_id = Column(Integer, nullable=True)  # Badge earned when series complete
    image_url = Column(String, nullable=True)  # Series artwork
    is_active = Column(Boolean, default=True)
    created_at = Column(String)


class PlayerSeriesProgress(Base):
    __tablename__ = "player_series_progress"
    id = Column(Integer, primary_key=True, index=True)
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    series_id = Column(Integer, index=True)  # References BadgeSeries.id
    badges_earned = Column(Integer, default=0)  # How many badges collected
    badges_needed = Column(Integer)  # Total badges in series
    is_completed = Column(Boolean, default=False)
    completed_at = Column(String, nullable=True)
    progress_data = Column(JSON, default=dict)  # Which badges are earned
    created_at = Column(String)
    updated_at = Column(String)


class SeasonalBadge(Base):
    __tablename__ = "seasonal_badges"
    id = Column(Integer, primary_key=True, index=True)
    badge_id = Column(Integer, index=True)  # References Badge.id
    season_name = Column(String, index=True)  # "January 2026", "Spring 2026"
    start_date = Column(String, index=True)  # YYYY-MM-DD
    end_date = Column(String, index=True)  # YYYY-MM-DD
    is_active = Column(Boolean, default=True)
    max_earners = Column(Integer, nullable=True)  # Limited number of players who can earn
    current_earners = Column(Integer, default=0)
    created_at = Column(String)


# Game Banner System
class GameBanner(Base):
    __tablename__ = "game_banners"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=True)  # Optional banner title
    message = Column(String)  # Banner message content
    banner_type = Column(String, default="info")  # info, warning, announcement, rules
    is_active = Column(Boolean, default=True)  # Whether banner is currently displayed
    background_color = Column(String, default="#3B82F6")  # Hex color code
    text_color = Column(String, default="#FFFFFF")  # Hex color code
    show_icon = Column(Boolean, default=True)  # Show icon based on type
    dismissible = Column(Boolean, default=False)  # Can users dismiss it
    created_at = Column(String)
    updated_at = Column(String, nullable=True)


# Notification System
class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True, index=True)
    delivery_key = Column(String, nullable=True, unique=True)
    player_profile_id = Column(Integer, index=True)  # References PlayerProfile.id
    notification_type = Column(String, index=True)  # game_start, game_end, turn_notification, etc.
    message = Column(String)  # Notification message content
    data = Column(JSON, nullable=True)  # Optional additional data as JSON
    is_read = Column(Boolean, default=False, index=True)  # Read status
    created_at = Column(String, index=True)  # ISO timestamp when notification was created


# Generated Pairings for Sunday Games (RNG Calculator)
class GeneratedPairing(Base):
    """Stores generated random pairings for a specific game date.

    Created by the Saturday afternoon RNG calculator job (or manually triggered).
    Displayed on the signup page and emailed to all signed-up players.
    """

    __tablename__ = "generated_pairings"
    id = Column(Integer, primary_key=True, index=True)
    game_date = Column(String, unique=True, index=True)  # YYYY-MM-DD format (Sunday's date)
    generated_at = Column(String, index=True)  # ISO timestamp when pairings were generated
    generated_by = Column(String, nullable=True)  # "scheduler" or admin user name if manual
    random_seed = Column(Integer, nullable=True)  # Seed used for reproducibility
    player_count = Column(Integer)  # Number of players included in pairings
    team_count = Column(Integer)  # Number of complete teams formed
    remaining_players = Column(Integer, default=0)  # Players not in a complete team
    pairings_data = Column(JSON)  # Full pairing details: teams, players, etc.
    notification_sent = Column(Boolean, default=False)  # Whether email blast was sent
    notification_sent_at = Column(String, nullable=True)  # When notification was sent
    created_at = Column(String)
    updated_at = Column(String, nullable=True)


# LivSow roster snapshots — change-log of team rosters parsed from the
# LivSow Google Sheet. A snapshot is stored only when the compacted roster
# (names + roles, no stats) differs from the latest confirmed snapshot.
class LivSowRosterSnapshot(Base):
    """One observed roster state. status: 'pending' (debounce candidate,
    awaiting re-observation >=30 min later) or 'confirmed'."""

    __tablename__ = "livsow_roster_snapshots"
    id = Column(Integer, primary_key=True, index=True)
    taken_at = Column(String, index=True)  # ISO timestamp
    season = Column(String, index=True)
    status = Column(String, default="pending", index=True)  # pending | confirmed
    roster_hash = Column(String, index=True)  # sha256 of canonical compact roster
    player_count = Column(Integer)  # rostered + free agents (sanity guards)
    roster = Column(JSON)  # {"teams": {name: [{"name","role"}]}, "free_agents": [names]}


# LivSow transactions — auto-derived from snapshot diffs (baseball-reference
# style: signings, releases, trades, role changes, free-agency moves).
class LivSowTransaction(Base):
    __tablename__ = "livsow_transactions"
    id = Column(Integer, primary_key=True, index=True)
    detected_at = Column(String, index=True)  # ISO timestamp
    season = Column(String, index=True)
    week_label = Column(String, nullable=True)  # e.g. "6/8" — latest week at detection
    snapshot_id = Column(Integer, index=True)  # FK-ish to livsow_roster_snapshots.id
    type = Column(String, index=True)  # signed|released|traded|role_change|joined|departed|renamed
    player_name = Column(String, index=True)  # display name (post-state for 'renamed')
    from_team = Column(String, nullable=True)
    to_team = Column(String, nullable=True)
    from_role = Column(String, nullable=True)
    to_role = Column(String, nullable=True)
    details = Column(JSON, nullable=True)
    deleted = Column(Boolean, default=False)


# LivSow media archive — videos (and images) harvested from the GroupMe
# group so clips survive chat scroll-off. Bytes stay on GroupMe's CDN;
# archived_url is reserved for future object-storage copies.
class LivSowMedia(Base):
    __tablename__ = "livsow_media"
    id = Column(Integer, primary_key=True, index=True)
    groupme_message_id = Column(String, unique=True, index=True)
    kind = Column(String, index=True)  # 'video' | 'image'
    url = Column(String)
    preview_url = Column(String, nullable=True)
    archived_url = Column(String, nullable=True)  # future: blob-storage copy
    author = Column(String, index=True)
    caption = Column(String, nullable=True)
    posted_at = Column(String, index=True)  # ISO timestamp from GroupMe
    harvested_at = Column(String)
    likes = Column(Integer, default=0)
    featured = Column(Boolean, default=False)  # admin curation hook
    deleted = Column(Boolean, default=False)


# LivSow team page content — captain-editable, no-code customization of a
# team's franchise page (motto, about blurb, announcement, logo URL).
# One row per team per season.
class LivSowTeamContent(Base):
    __tablename__ = "livsow_team_content"
    id = Column(Integer, primary_key=True, index=True)
    team_slug = Column(String, index=True)
    season = Column(String, index=True)
    motto = Column(String, nullable=True)
    about = Column(String, nullable=True)
    announcement = Column(String, nullable=True)
    logo_url = Column(String, nullable=True)
    updated_by = Column(String, nullable=True)  # display name of editor
    updated_at = Column(String, nullable=True)


class LegacyRosterPlayer(Base):
    """Canonical roster of player names — the single source of truth for who
    is a recognized WGP player.

    This table mirrors the fixed dropdown on Jeff Green's legacy tee sheet
    (thousand-cranes.com/WolfGoatPig), which only accepts signups for names it
    already knows. Seeded from data/legacy_players.json; an admin adds names
    here once they exist on the legacy dropdown. All canonical reads
    (onboarding dropdown, fuzzy matching, validation) come from this table —
    never from pending captures (see PendingLegacyPlayer).
    """

    __tablename__ = "legacy_roster"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True)
    source = Column(String, default="seed")  # "seed" | "admin" | "promoted"
    added_at = Column(String, nullable=True)
    notes = Column(String, nullable=True)


class AppConfig(Base):
    """Single-row app-wide configuration, keyed by name.

    The 'features' row stores a JSON dict of feature flags.
    """

    __tablename__ = "app_config"
    name = Column(String, primary_key=True)
    value = Column(MutableDict.as_mutable(JSON), nullable=False, default=dict)


class PendingLegacyPlayer(Base):
    """Queue of self-signed-up golfers who have no match on the canonical
    roster yet.

    Captured (not promoted) when a brand-new player signs up via Auth0 and
    no canonical name matches. Kept structurally separate from
    legacy_roster so a pending name can NEVER leak into canonical reads and
    falsely validate — their signups would silently fail at the legacy CGI
    until Jeff adds them to his dropdown. An admin promotes a pending row
    into legacy_roster once that manual step is done.
    """

    __tablename__ = "pending_legacy_players"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, index=True)
    email = Column(String, nullable=True, index=True)
    player_profile_id = Column(Integer, nullable=True, index=True)
    status = Column(String, default="pending", index=True)  # "pending" | "promoted" | "dismissed"
    created_at = Column(String)
    resolved_at = Column(String, nullable=True)
    notes = Column(String, nullable=True)


class AccountClaim(Base):
    """A returning player's request to be connected to their original profile.

    Created when someone picks a roster name held by an active profile with no
    login. An admin approves (moves the login onto the original, retires the
    requester's stray profile) or dismisses it.
    """

    __tablename__ = "account_claims"
    id = Column(Integer, primary_key=True, index=True)
    requester_profile_id = Column(Integer, nullable=False, index=True)
    target_profile_id = Column(Integer, nullable=False, index=True)
    canonical_name = Column(String, nullable=False)
    requester_email = Column(String, nullable=True)
    status = Column(String, nullable=False, default="pending", server_default="pending", index=True)
    created_at = Column(String)
    resolved_at = Column(String, nullable=True)
    resolved_by = Column(String, nullable=True)


from .models_participant_correction import ParticipantCorrectionAudit  # noqa: E402, F401

# Register identity evidence only after existing model declarations.
from .models_round_identity import (  # noqa: E402, F401
    RoundAlias,
    RoundDelivery,
    RoundFieldHead,
    RoundIdentityLease,
    RoundIssue,
    RoundMigrationCheckpoint,
    RoundObservation,
    RoundRequest,
    RoundResolution,
    RoundSource,
)
