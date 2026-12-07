"""Commissioner chat endpoint — natural language queries over game history and rules.

Uses Vertex Gemini with the full WGP ruleset and live DB context as the system
prompt, so players can ask anything: rules clarifications, historical stats,
leaderboard questions, head-to-head records.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import sqlglot
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlglot import exp

from ..database import get_db
from ..services.auth_service import get_current_auth0_user
from ..services.commissioner_llm_service import commissioner_provider, llm_generate
from ..utils.api_helpers import ApiResponse, handle_api_errors

logger = logging.getLogger("app.routers.commissioner")

router = APIRouter(prefix="/api/commissioner", tags=["commissioner"])
WGP_RULES = """
You are the Wolf Goat Pig Commissioner — an authoritative, friendly rules expert and
statistician for this private golf betting game played at Wing Point Golf & Country Club.

## The Game: Wolf Goat Pig (WGP)

### Core Structure
4-player game (5-man and 6-man variants exist). Players rotate as Captain each hole.
Captain tees off first, then chooses a partner or goes solo before all others have hit.

### Betting Phases (4-player)
- Holes 1–12: Regular play, 1Q base wager
- Holes 13–16: Vinnie's Variation — base wager doubles to 2Q
- Holes 17–18: Hoepfinger — the Goat (player furthest down) picks tee position and
  can invoke Joe's Special to set the wager at 2, 4, or 8 quarters

### Captain Rules
- Captain tees first, then picks a partner from players who haven't hit yet
- If declined, the declining player goes solo AND the bet doubles
- Captain can go solo voluntarily (becomes "the Pig") — bet doubles
- The Duncan: Captain declares solo BEFORE hitting → wins 3Q for every 2Q wagered

### Carry-Over
- If a hole is tied (halved), the wager carries over to the next hole (doubles)
- Consecutive carry-overs are blocked — second straight push resets, doesn't stack

### Special Rules
- **Karl Marx Rule**: When quarters can't divide evenly, the player furthest down pays/wins less
- **The Float**: Each Captain gets one Float per round — invoke before anyone hits to double the base wager
- **The Option**: If the Captain is the Goat, the bet automatically doubles unless turned off
- **Creecher Feature**: Handicap strokes — easiest 6 holes get half-stroke; net handicaps relative to lowest
- **Line of Scrimmage**: Can't offer a double after passing the furthest ball from the hole
- **Big Dick**: On 18th tee, biggest winner can go solo vs everyone — all or nothing
- **Aardvark** (5-man): 5th player can ask to join a team after it forms; rejection doubles the bet
- **Joe's Special**: At Hoepfinger start, the Goat sets the starting value: 2, 4, or 8Q

### Scoring
- Quarters (Q) are the betting unit
- Team with best ball wins; ties carry over
- Zero-sum: total quarters won = total quarters lost across all players
""".strip()


class ChatRequest(BaseModel):
    message: str
    game_state: dict[str, Any] | None = None


def _build_data_context(db: Session) -> str:
    """Build leaderboard and player context from the application database only."""
    from sqlalchemy import func

    from .. import models

    lines = []

    # Canonical mode never reads a raw cache or name-joined aggregate.
    from ..services.canonical_round_reads import canonical_mode
    from ..services.unified_data_service import get_unified_data_service

    if canonical_mode(db):
        rows = get_unified_data_service(db).get_unified_leaderboard()
        lines.append("## Standings (every scored round, same total as the player profile)")
        lines.extend(
            f"  {i}. {r.member}: {r.quarters:+g}Q over {r.rounds} scored rounds; "
            f"{r.known_participation_count} known appearances"
            for i, r in enumerate(rows[:20], 1)
        )
    # Legacy only before cutover.
    try:
        rows = (
            []
            if canonical_mode(db)
            else (
                db.query(
                    models.LegacyRound.member,
                    func.sum(models.LegacyRound.score).label("quarters"),
                    func.count(models.LegacyRound.id).label("rounds"),
                )
                # Exclude unattested member self-posts (status='pending') — they must
                # not reach standings until a foursome peer attests. Matches the
                # filter in unified_data_service / spreadsheet_sync read paths.
                .filter(models.LegacyRound.status != "pending")
                .group_by(models.LegacyRound.member)
                .order_by(func.sum(models.LegacyRound.score).desc())
                .limit(20)
                .all()
            )
        )
        if rows:
            lines.append("## Current Season Leaderboard")
            for i, row in enumerate(rows, 1):
                avg = row.quarters / row.rounds if row.rounds else 0
                lines.append(
                    f"  {i}. {row.member}: {row.quarters:+d}Q over {row.rounds} rounds (avg {avg:+.1f}Q/round)"
                )
        elif not canonical_mode(db):
            lines.append("## Leaderboard\n  (no historical data synced yet — run /data/sync-sheets)")
    except Exception as exc:
        logger.warning("Could not load leaderboard from DB: %s", exc)

    # Registered players with handicaps
    try:
        players = db.query(models.PlayerProfile).order_by(models.PlayerProfile.name).all()
        if players:
            lines.append("\n## Registered Players")
            for p in players:
                lines.append(f"  - {p.name} (handicap: {p.handicap})")
    except Exception as exc:
        logger.warning("Could not load players: %s", exc)

    return "\n".join(lines)


def _build_game_context(game_state: dict[str, Any] | None) -> str:
    if not game_state:
        return ""
    lines = ["## Current Game State"]
    if game_state.get("current_hole"):
        lines.append(f"  Current hole: {game_state['current_hole']}")
    if game_state.get("players"):
        lines.append("  Players:")
        for p in game_state["players"]:
            name = p.get("name", "?")
            score = p.get("score", 0)
            lines.append(f"    - {name}: {score:+d}Q")
    return "\n".join(lines)


@router.post("/chat", dependencies=[Depends(get_current_auth0_user)])
@handle_api_errors(operation_name="commissioner chat")
async def commissioner_chat(
    request: ChatRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Ask the Commissioner a question about rules or game history."""
    data_context = _build_data_context(db)
    game_context = _build_game_context(request.game_state)

    system = WGP_RULES
    if data_context:
        system += f"\n\n{data_context}"
    if game_context:
        system += f"\n\n{game_context}"
    system += (
        "\n\nAnswer concisely and conversationally. "
        "For rules questions, be authoritative. "
        "For stats questions, cite specific numbers from the data above. "
        "If you don't have data to answer a stats question, say so honestly."
    )

    response_text = await llm_generate(request.message, system)
    return ApiResponse.success(data={"response": response_text})


# ---------------------------------------------------------------------------
# Data Chat — "Ask Commissioner Hover Over"
# ---------------------------------------------------------------------------

CANONICAL_DATA_SCHEMA = """
## Canonical read authority
Use ONLY canonical_round_results for accepted current-season scores. It is a
filtered projection of persisted UUID/participant results: known played date,
explicit configured season, whole-game score eligibility, verified profile link,
and no retracted game/participant. Unknown detail is unavailable, not zero.
Columns: game_id, participant_id, player_profile_id, member, score (fractional
quarters), played_on, raw_date, location, "group", detail_coverage,
score_eligible, accepted_revision.
Group profiles by player_profile_id (member is a label, not identity).
Guests are excluded here, as on the profile leaderboard; guest-inclusive extreme
scores and all-time/incomplete history are not available through this SQL view.
COUNT(*) is scored appearances, not all known participation. Standings rank by
SUM(score); never join or union raw caches or raw game tables. Accepted scores
remain visible while proposals are disputed. Held unbound observations add none.
""".strip()


DATA_SCHEMA = """
## Queryable Tables

### Table-selection rules (read first)
- Club season standings, leaderboard, historical rounds, quarters won/lost,
  "who's winning the season", "how many rounds has X played" → ALWAYS use
  `legacy_rounds_official`. That is the authoritative Wing Point season data
  (hundreds of rounds from the Google Sheet + attested member posts).
- `player_statistics` / `game_records` / `game_player_results` cover ONLY games
  scored live inside this app (a small subset). Never use them for the club
  season leaderboard — they will look empty or absurdly thin.
- Club standings are determined ONLY by total quarters (`SUM(score)`).
  Do not calculate, rank by, or narrate wins, win percentage, or winning
  rounds. Round count may be shown only as supporting sample-size context.

### legacy_rounds_official
Columns: id, date, "group", member, score, location, duration, source, synced_at
IMPORTANT: `group` is a PostgreSQL reserved word — always quote it as "group" in queries.
Note: Uses `member` (string name) not a foreign key. Player matching requires
`player_profiles.name` or `player_profiles.legacy_name`.
ALWAYS query `legacy_rounds_official` (NOT `legacy_rounds`) — it is the official
view that excludes unattested member self-posts (status='pending'). The raw
`legacy_rounds` table is not queryable.

### player_profiles
Columns: id, name, legacy_name, email, handicap, ghin_id, ghin_last_updated,
avatar_url, created_at, updated_at, last_played, is_active, is_ai,
playing_style, description
(EXCLUDED columns: foretees_password_encrypted, foretees_username, preferences,
personality_traits, strengths, weaknesses)

### player_statistics
In-app WGP game aggregates ONLY (not the club season). Sparse — often just a
handful of players who have finished a live-scored round in the app.
Columns: id, player_id, games_played, games_won, total_earnings, holes_played,
holes_won, avg_earnings_per_hole, betting_success_rate, successful_bets,
total_bets, partnership_success_rate, partnerships_formed, partnerships_won,
solo_attempts, solo_wins, ping_pong_count, ping_pong_wins,
invisible_aardvark_appearances, invisible_aardvark_wins, duncan_attempts,
duncan_wins, tunkarri_attempts, tunkarri_wins, big_dick_attempts,
big_dick_wins, eagles, birdies, pars, bogeys, double_bogeys,
worse_than_double, current_win_streak, current_loss_streak, best_win_streak,
worst_loss_streak, times_as_wolf, times_as_goat, times_as_pig,
times_as_aardvark, last_updated

### game_records
In-app completed games ONLY (not sheet history).
Columns: id, game_id, course_name, game_mode, player_count,
total_holes_played, game_duration_minutes, created_at, completed_at,
final_scores

### game_player_results
Per-player rows for in-app games ONLY.
Columns: id, game_record_id, player_profile_id, player_name, final_position,
total_earnings, holes_won, successful_bets, total_bets, partnerships_formed,
partnerships_won, solo_attempts, solo_wins, ping_pongs, ping_pongs_won,
duncan_attempts, duncan_wins, tunkarri_attempts, tunkarri_wins,
big_dick_attempts, big_dick_wins, hole_scores (JSON), performance_metrics (JSON),
created_at
Note: hole_scores is a JSON array of per-hole objects with keys: hole, quarters,
gross_score, teams, wager, phase. The column type is json (not jsonb).
IMPORTANT: To query hole_scores, use this exact pattern:
  CROSS JOIN json_array_elements(gpr.hole_scores) AS h
Then access fields with ->> operator (NOT dot notation): (h->>'hole')::int, (h->>'quarters')::numeric, h->>'gross_score'
Example: SELECT gpr.player_name, (h->>'hole')::int AS hole, (h->>'quarters')::numeric AS quarters FROM game_player_results gpr CROSS JOIN json_array_elements(gpr.hole_scores) AS h WHERE gpr.player_name ILIKE '%Stuart%' ORDER BY (h->>'hole')::int

### ghin_scores
Columns: id, player_profile_id, ghin_id, score_date, course_name, tees,
score, course_rating, slope_rating, differential, posted,
handicap_index_at_time, synced_at

### ghin_handicap_history
Columns: id, player_profile_id, ghin_id, effective_date, handicap_index,
revision_reason, scores_used_count, synced_at

## Relationships
- player_statistics.player_id → player_profiles.id
- game_player_results.game_record_id → game_records.id
- game_player_results.player_profile_id → player_profiles.id
- ghin_scores.player_profile_id → player_profiles.id
- ghin_handicap_history.player_profile_id → player_profiles.id
""".strip()

_ALLOWED_TABLES = {
    # `legacy_rounds_official` is a view that excludes unattested member
    # self-posts (status='pending'). The raw `legacy_rounds` table is
    # deliberately NOT allowed, so pending rounds can never surface through
    # the Commissioner's read-only SQL path — even if the LLM names the raw
    # table, _validate_sql rejects the query.
    "legacy_rounds_official",
    "canonical_round_results",
    "player_profiles",
    "player_statistics",
    "game_records",
    "game_player_results",
    "ghin_scores",
    "ghin_handicap_history",
}

_DENIED_COLUMNS = {
    "foretees_password_encrypted",
    "foretees_username",
    "preferences",
    "personality_traits",
    "strengths",
    "weaknesses",
}

_DENIED_TABLES = {
    # Physical tables that must NEVER be referenced directly, regardless of
    # quoting, schema-qualification, or CTE aliasing. `legacy_rounds` holds
    # unattested member self-posts (status='pending'); only the filtered
    # `legacy_rounds_official` view is sanctioned. This denylist takes
    # precedence over the allow-list, so a CTE named `legacy_rounds` cannot
    # whitelist the raw table.
    "legacy_rounds",
}

_DANGEROUS_KEYWORDS = {
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "GRANT",
    "REVOKE",
    "EXEC",
}


def _base_name(ident: str) -> str:
    """Normalize an identifier to its unquoted, lowercase base table name.

    Handles schema-qualified forms (schema.table, "schema"."table") by taking
    the final segment, then strips surrounding double-quotes.
    """
    last_segment = re.split(r"\s*\.\s*", ident.strip())[-1].strip()
    if last_segment.startswith('"') and last_segment.endswith('"'):
        last_segment = last_segment[1:-1]
    return last_segment.lower()


def _validate_sql(sql: str) -> bool:
    """Return True if *sql* is a safe, read-only SELECT against allowed tables."""
    # Strip single-line comments
    cleaned = re.sub(r"--[^\n]*", " ", sql)
    # Strip block comments
    cleaned = re.sub(r"/\*.*?\*/", " ", cleaned, flags=re.DOTALL)
    # Normalize whitespace
    cleaned = " ".join(cleaned.split()).strip()
    # Strip a single trailing semicolon (Gemini adds these routinely)
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()

    # Must start with SELECT or WITH (CTEs)
    first_word = cleaned.split()[0].upper() if cleaned.split() else ""
    if first_word not in ("SELECT", "WITH"):
        return False

    # Reject semicolons (multi-statement injection)
    if ";" in cleaned:
        return False

    upper = cleaned.upper()

    # Reject dangerous keywords (word-boundary check)
    for kw in _DANGEROUS_KEYWORDS:
        if re.search(rf"\b{kw}\b", upper):
            return False

    # Check denied columns
    lower = cleaned.lower()
    for col in _DENIED_COLUMNS:
        if col in lower:
            return False

    # Enumerate table references and CTE names with a real SQL parser rather
    # than regex. sqlglot walks the entire AST, so comma/implicit joins,
    # explicit JOINs, subqueries, CTE bodies, set operations (UNION/…), and
    # nested CTEs are all covered — closing the regex whack-a-mole bypasses.
    # Parse with the Postgres dialect (prod), and FAIL CLOSED if it can't parse.
    try:
        tree = sqlglot.parse_one(cleaned, dialect="postgres")
    except Exception:
        return False
    if tree is None:
        return False

    # CTE names declared in the query are valid aliases for FROM/JOIN targets.
    cte_names = {_base_name(cte.alias) for cte in tree.find_all(exp.CTE)}
    # A CTE may not be named after a denied physical table — that would
    # whitelist the forbidden name. Denylist takes precedence over aliasing.
    if any(name in _DENIED_TABLES for name in cte_names):
        return False
    allowed = _ALLOWED_TABLES | cte_names

    # Every real table reference anywhere in the tree. exp.Table.name yields the
    # unquoted base table name (handles quoting + schema qualification); we
    # normalize again via _base_name for defense in depth. Function calls do not
    # produce Table nodes, so they need no special handling.
    # Skip nodes whose normalized base name is empty: those are table-valued
    # function output wrappers (e.g. CROSS JOIN json_array_elements(...)), not
    # physical table references. The denied physical table always surfaces with
    # a non-empty name, so this cannot reopen a leak.
    table_refs = {name for tbl in tree.find_all(exp.Table) if (name := _base_name(tbl.name))}

    # Denylist takes PRECEDENCE over the allow-list: a physical table in
    # _DENIED_TABLES is unreachable even if a same-named CTE aliases it.
    for tbl in table_refs:
        if tbl in _DENIED_TABLES:
            return False
    for tbl in table_refs:
        if tbl not in allowed:
            return False

    return True


_SQL_TIMEOUT_MS = 5000


def _execute_readonly_sql(db: Session, sql: str, row_limit: int = 100) -> dict:
    """Execute a read-only SQL statement and return columnar results."""
    try:
        from ..services.canonical_round_reads import canonical_mode

        if canonical_mode(db):
            tree = sqlglot.parse_one(sql, dialect="postgres")
            refs = {_base_name(t.name) for t in tree.find_all(exp.Table)}
            if refs & {
                "legacy_rounds",
                "legacy_rounds_official",
                "game_records",
                "game_player_results",
                "player_statistics",
            }:
                return {"error": "Canonical mode permits results only through canonical_round_results"}
        # Enforce row limit
        upper = sql.upper().strip()
        limit_match = re.search(r"\bLIMIT\s+(\d+)", upper)
        if limit_match:
            existing_limit = int(limit_match.group(1))
            if existing_limit > row_limit:
                sql = re.sub(
                    r"(?i)\bLIMIT\s+\d+",
                    f"LIMIT {row_limit}",
                    sql,
                )
        else:
            sql = f"{sql.rstrip().rstrip(';')} LIMIT {row_limit}"

        bind = db.get_bind()
        if bind.dialect.name == "postgresql":
            # Defense in depth behind _validate_sql: a fresh connection in a
            # READ ONLY transaction with a hard timeout, always rolled back.
            # Model-written SQL can neither write nor hold a connection open.
            with bind.connect() as conn, conn.begin() as txn:
                conn.execute(text("SET TRANSACTION READ ONLY"))
                conn.execute(text(f"SET LOCAL statement_timeout = {_SQL_TIMEOUT_MS}"))
                result = conn.execute(text(sql))
                columns = list(result.keys())
                rows = [list(row) for row in result.fetchall()]
                txn.rollback()
        else:
            result = db.execute(text(sql))
            columns = list(result.keys())
            rows = [list(row) for row in result.fetchall()]
        truncated = len(rows) >= row_limit

        return {
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
        }
    except Exception as exc:
        return {"error": str(exc)}


class DataChatRequest(BaseModel):
    question: str


@router.post("/data-chat", dependencies=[Depends(get_current_auth0_user)])
@handle_api_errors(operation_name="commissioner data chat")
async def commissioner_data_chat(
    request: DataChatRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Ask Commissioner Hover Over a data question about the WGP database."""
    # Season snapshot so leaderboard questions have ground truth even before SQL.
    data_context = _build_data_context(db)
    # End the read transaction so its pooled connection is free during the LLM
    # call; _execute_readonly_sql checks out its own read-only connection.
    db.rollback()

    if commissioner_provider() == "vertex":
        from ..services.commissioner_adk_service import run_data_chat_adk

        result = await run_data_chat_adk(db, request.question, data_context)
        return ApiResponse.success(data=result)

    # Groq fallback: two-step SQL generation + narration (no ADK tools).
    system = f"""{WGP_RULES}

{DATA_SCHEMA}

{data_context}

You are Commissioner Hover Over — the all-knowing statistician and historian of Wolf Goat Pig.
You have access to the full game database. When asked a data question, respond with a SQL query
wrapped in ```sql ... ``` code blocks. Use PostgreSQL syntax.

Default to `legacy_rounds_official` for ANY season / leaderboard / standings /
"who's ahead" / rounds-played / historical-performance question. Only use
`player_statistics` when the question explicitly asks about in-app live games,
solo rates, streaks, or hole-by-hole app scoring.
For club standings, total quarters is the only ranking metric. Do not select,
calculate, or discuss wins or win percentage unless the user explicitly asks.

If the question is purely about rules (not data), respond directly without SQL.
If you're unsure which player is meant, use ILIKE with wildcards for fuzzy matching.

Example queries:
- "Who is leading / leaderboard / standings?" → SELECT member, SUM(score) AS total_quarters, COUNT(*) AS rounds FROM legacy_rounds_official GROUP BY member ORDER BY total_quarters DESC LIMIT 20
- "Who has the most quarters?" → SELECT member, SUM(score) as total_quarters FROM legacy_rounds_official GROUP BY member ORDER BY total_quarters DESC LIMIT 10
- "Stuart's handicap history" → SELECT effective_date, handicap_index FROM ghin_handicap_history gh JOIN player_profiles pp ON gh.player_profile_id = pp.id WHERE pp.name ILIKE '%Stuart%' ORDER BY effective_date
- "How many rounds per player?" → SELECT member, COUNT(*) as rounds FROM legacy_rounds_official GROUP BY member ORDER BY rounds DESC
- "Best single round ever?" → SELECT member, score, date, location FROM legacy_rounds_official ORDER BY score DESC LIMIT 5
- "Who goes solo the most?" → SELECT pp.name, ps.solo_attempts, ps.solo_wins FROM player_statistics ps JOIN player_profiles pp ON ps.player_id = pp.id WHERE ps.solo_attempts > 0 ORDER BY ps.solo_attempts DESC"""

    from ..services.canonical_round_reads import canonical_mode

    if canonical_mode(db):
        system = f"{WGP_RULES}\n\n{CANONICAL_DATA_SCHEMA}\n\n{data_context}\nReturn PostgreSQL SELECT in a sql code block, or answer rules directly."
    step1_text = await llm_generate(request.question, system)

    # Step 2: Extract SQL from ```sql ... ``` blocks
    sql_match = re.search(r"```sql\s*(.*?)\s*```", step1_text, re.DOTALL)

    if not sql_match:
        # No SQL — this is a rules-only answer
        return ApiResponse.success(
            data={
                "response": step1_text,
                "table_data": None,
                "sql_used": None,
            }
        )

    sql = sql_match.group(1).strip().rstrip(";")

    # Validate the SQL
    if not _validate_sql(sql):
        return ApiResponse.success(
            data={
                "response": (
                    "The Commissioner attempted a query that didn't pass safety "
                    "validation. Please rephrase your question."
                ),
                "table_data": None,
                "sql_used": sql,
            }
        )

    # Execute the SQL
    results = _execute_readonly_sql(db, sql)

    if "error" in results:
        return ApiResponse.success(
            data={
                "response": (f"The Commissioner's query hit a snag: {results['error']}. Try rephrasing your question."),
                "table_data": None,
                "sql_used": sql,
            }
        )

    # Step 3: Ask Gemini to narrate the results
    narration_system = (
        "You are Commissioner Hover Over — the all-knowing statistician and "
        "historian of Wolf Goat Pig. Narrate the following query results in "
        "your voice: authoritative, colorful golf commentary, using specific "
        "numbers from the data. Keep it concise but entertaining. For club "
        "standings, total quarters is the only meaningful outcome: never "
        "invent or emphasize wins, win percentage, or placement based on "
        "anything other than total quarters. Round count is context only."
    )

    narration_prompt = (
        f"The user asked: {request.question}\n\nSQL executed: {sql}\n\nResults (columns: {results['columns']}):\n"
    )
    for row in results["rows"]:
        narration_prompt += f"  {row}\n"
    if results["truncated"]:
        narration_prompt += "\n(Results were truncated to 100 rows.)"

    narration_text = await llm_generate(narration_prompt, narration_system)

    return ApiResponse.success(
        data={
            "response": narration_text,
            "table_data": results,
            "sql_used": sql,
        }
    )
