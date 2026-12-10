"""Service for syncing game data with the WGP Dashboard Google Sheet.

This service syncs the Wolf Goat Pig app with the season Google Sheet:
- Season of record (reads + writes): https://docs.google.com/spreadsheets/d/141s8V_UACdBc8Xg17W0UhWxd08BMbEImkXOSPa66RfQ

Sheet Structure:
- Dashboard: Leaderboard summary (auto-calculated from Details)
- Details: Raw round data with columns:
  - A: Date (DD-Mon format, e.g., "21-Jul")
  - B: Group (A, B, C, D - for multiple groups on same day)
  - C: Member (player name)
  - D: Score (quarters won/lost, e.g., 153 or -78)
  - E: Location (e.g., "Wing Point")
  - F: Duration (e.g., "3:55:00")

The service uses Google Sheets API v4 with OAuth credentials.

To enable write access:
1. Share the season spreadsheet with stuagano@gmail.com as Editor
2. Ensure gcloud is authenticated with that account:
   gcloud auth application-default login --scopes="openid,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/spreadsheets,https://www.googleapis.com/auth/drive"
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..observability.report import report_exception
from .member_aliases import SHEET_SOURCES
from .round_snapshot import SheetRound, SheetSnapshot, fetch_round_snapshot  # noqa: F401


def refresh_round_history(db) -> dict[str, Any]:
    """Shared entry for scheduler and both admin refreshes; no cache fallback."""
    from app.schemas.round_identity import read_round_identity_config

    from .round_identity import sync_round_snapshot

    config = read_round_identity_config(db)
    db.rollback()
    if config.mode == "legacy":
        return _refresh_legacy_history(db, expected_epoch=config.epoch)
    if config.mode != "canonical":
        # Paused mode never reads or replaces the legacy cache.
        return {
            "success": False,
            "status": "held",
            "reason": "canonical_ingestion_not_enabled",
            "held": 1,
            "synced": 0,
            "rows_synced": 0,
        }
    scope = f"{PRIMARY_SHEET_ID}:{PRIMARY_SHEET_TAB_GID}:{config.season if config.season is not None else 'unknown'}"
    from .round_sheet_contract import approved_contract

    contract = approved_contract(db, scope)
    db.rollback()
    snapshot = fetch_round_snapshot(scope, season_year=config.season, **({"contract": contract} if contract else {}))
    outcomes = sync_round_snapshot(db, snapshot)
    held = sum(o.status == "held" for o in outcomes)
    accepted = sum(o.status == "accepted" for o in outcomes)
    return {
        "success": not held,
        "status": "held" if held else "ok",
        "complete": snapshot.complete,
        "parse_errors": len(snapshot.errors) + sum(bool(r.raw_payload.get("parse_errors")) for r in snapshot.rounds),
        "held": held,
        "accepted": accepted,
        "unchanged": sum(o.status == "unchanged" for o in outcomes),
        "synced": accepted,
        "rows_synced": accepted,
    }


def _refresh_legacy_history(db, *, expected_epoch):
    """Existing pre-cutover cache refresh, fenced independently of canonical IO."""
    from sqlalchemy.orm import Session

    from app import models
    from app.schemas.round_identity import read_round_identity_config
    from app.utils.time import utc_now

    from .round_identity import acquire_reconciliation_lock
    from .unified_data_service import get_unified_data_service

    held = {"success": False, "status": "held", "held": 1, "synced": 0, "rows_synced": 0}
    engine = db.get_bind()
    try:
        # A separate read session prevents a source read from holding config or
        # cache locks, or publishing an unrelated caller transaction.
        with Session(engine) as reader:
            rounds = get_unified_data_service(db=reader).get_all_rounds(include_database=False, use_sheet_cache=False)
        if not rounds:
            return held
        with Session(engine) as tx, tx.begin():
            acquire_reconciliation_lock(tx)
            # Absent config means the historical default legacy mode. Create it
            # under the global lock so the row can fence concurrent cutover.
            config_row = tx.query(models.AppConfig).filter_by(name="round_identity").with_for_update().one_or_none()
            if config_row is None:
                tx.add(models.AppConfig(name="round_identity", value={"mode": "legacy", "epoch": 0}))
                tx.flush()
            fresh = read_round_identity_config(tx)
            if fresh.mode != "legacy" or fresh.epoch != expected_epoch:
                return held
            tx.query(models.LegacyRound).filter(models.LegacyRound.source.in_(SHEET_SOURCES)).delete(
                synchronize_session=False
            )
            stamp = utc_now().isoformat()
            for row in rounds:
                tx.add(
                    models.LegacyRound(
                        date=row.date_sortable,
                        group=row.group,
                        member=row.member,
                        score=row.score,
                        location=row.location or "",
                        duration=row.duration,
                        source=row.source,
                        synced_at=stamp,
                    )
                )
        db.expire_all()
        return {"success": True, "status": "ok", "held": 0, "synced": len(rounds), "rows_synced": len(rounds)}
    except Exception:
        logger.warning("Legacy history refresh held after failure")
        return held


def _sheets_metadata_get(sheet_id: str) -> dict[str, Any] | None:
    """Fetch tab IDs/dimensions; never guess a title or a history ceiling."""
    token = _get_access_token()
    if not token:
        return None
    url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}?fields=sheets.properties"
    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}", "x-goog-user-project": QUOTA_PROJECT}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())
    except Exception:
        logger.warning("Sheets metadata read failed")
        return None


logger = logging.getLogger(__name__)

# Spreadsheet IDs — PRIMARY_SHEET_ID can be overridden via LEADERBOARD_SHEET_ID env var
PRIMARY_SHEET_ID = os.environ.get("LEADERBOARD_SHEET_ID", "141s8V_UACdBc8Xg17W0UhWxd08BMbEImkXOSPa66RfQ")
# Season of record only — app→sheet writes go to the same workbook as reads.
WRITABLE_SHEET_ID = PRIMARY_SHEET_ID

# Tab GID for the leaderboard view (Details tab)
PRIMARY_SHEET_TAB_GID = os.environ.get("LEADERBOARD_SHEET_TAB_GID", "474065919")

# GCP quota project for API calls (stuagano@gmail.com's project)
QUOTA_PROJECT = "stuartgano-n8n"


@dataclass
class RoundResult:
    """A single player's result from a round."""

    date: str  # DD-Mon format (e.g., "21-Jul")
    group: str  # A, B, C, D
    member: str  # Player name
    score: int  # Quarters (positive = won, negative = lost)
    location: str  # Course name
    duration: str | None = None  # HH:MM:SS format


@dataclass
class RoundSummary:
    """Summary of a complete round (all players in a group)."""

    date: str
    group: str
    location: str
    duration: str | None
    players: list[RoundResult]

    @property
    def player_count(self) -> int:
        return len(self.players)

    @property
    def total_score(self) -> int:
        """Should sum to 0 for a valid round."""
        return sum(p.score for p in self.players)


def _get_access_token() -> str | None:
    """Get a Google OAuth access token.

    Production uses GOOGLE_OAUTH_CREDENTIALS (a refresh-token blob). When it is set
    we use it EXCLUSIVELY — a failure surfaces as one actionable error rather than
    silently falling through to the dev-only gcloud CLI (which doesn't exist in
    prod and was spamming Sentry with a misleading "gcloud not found"). The gcloud
    path is for local dev only, where no creds env is configured.
    """
    oauth_creds_json = os.environ.get("GOOGLE_OAUTH_CREDENTIALS")
    if oauth_creds_json:
        try:
            creds = json.loads(oauth_creds_json)
        except Exception as e:
            logger.error(f"GOOGLE_OAUTH_CREDENTIALS is not valid JSON: {e}")
            return None
        refresh_token = creds.get("refresh_token")
        client_id = creds.get("client_id")
        client_secret = creds.get("client_secret")
        if not (refresh_token and client_id and client_secret):
            logger.error(
                "GOOGLE_OAUTH_CREDENTIALS is set but incomplete — it needs refresh_token, "
                "client_id, and client_secret. Google Sheets access is disabled until fixed."
            )
            return None
        try:
            data = urllib.parse.urlencode(
                {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                }
            ).encode("utf-8")
            req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data, method="POST")
            with urllib.request.urlopen(req, timeout=10) as response:
                result = json.loads(response.read())
            access_token = result.get("access_token")
            if access_token:
                return access_token  # type: ignore[no-any-return]
            logger.error(
                "GOOGLE_OAUTH_CREDENTIALS token exchange returned no access_token "
                f"(refresh token expired/revoked?): {result.get('error_description') or result.get('error') or result}"
            )
            return None
        except Exception as e:
            logger.error(f"GOOGLE_OAUTH_CREDENTIALS token exchange failed (refresh token expired/revoked?): {e}")
            return None

    # Local-dev fallback only (no creds env): the gcloud CLI. It's absent in prod,
    # so a missing binary is an expected, non-actionable condition → WARNING, not an
    # error, to keep it out of Sentry.
    try:
        result = subprocess.run(
            ["gcloud", "auth", "application-default", "print-access-token"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0:
            return result.stdout.strip()
        logger.warning(f"gcloud access token unavailable: {result.stderr.strip()}")
        return None
    except FileNotFoundError:
        logger.warning(
            "Google Sheets access not configured: GOOGLE_OAUTH_CREDENTIALS is unset and the "
            "gcloud CLI is unavailable (expected in production)."
        )
        return None
    except Exception as e:
        logger.warning(f"gcloud access token attempt failed: {e}")
        return None


def _sheets_api_get(sheet_id: str, range_spec: str, *, identity: bool = False) -> dict[str, Any] | None:
    """Make a GET request to the Sheets API."""
    token = _get_access_token()
    if not token:
        return None

    url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{urllib.parse.quote(range_spec, safe='')}"
    if identity:
        url += "?valueRenderOption=UNFORMATTED_VALUE&dateTimeRenderOption=FORMATTED_STRING"

    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "x-goog-user-project": QUOTA_PROJECT,
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.loads(response.read())  # type: ignore[no-any-return]
    except Exception as e:
        report_exception(e)
        logger.error(f"Sheets API GET failed: {e}")
        return None


def _sheets_identity_write(sheet_id, range_spec, values, *, updates=None):
    """One RAW request; never retries an ambiguous network response."""
    token = _get_access_token()
    if not token:
        raise ValueError("Sheets credentials unavailable")
    if updates is None:
        endpoint = (
            f"values/{urllib.parse.quote(range_spec, safe='')}:append?valueInputOption=RAW&insertDataOption=INSERT_ROWS"
        )
        body = {"values": values}
    else:
        endpoint = "values:batchUpdate"
        title = range_spec.rsplit("!", 1)[0]
        from .round_sheet_contract import column_name

        body = {
            "valueInputOption": "RAW",
            "data": [
                {"range": f"{title}!{column_name(col + 1)}{index}", "values": [[value]]}
                for index, row, old in updates
                for col, value in enumerate(row)
                if value != (old[col] if col < len(old) else "")
            ],
        }
    request = urllib.request.Request(
        f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/{endpoint}",
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "x-goog-user-project": QUOTA_PROJECT,
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        receipt = json.loads(response.read())
    if receipt.get("spreadsheetId") != sheet_id:
        raise ValueError("Unexpected Sheets receipt")
    return receipt


def write_identity_round(job, contract, snapshot):
    """Called only by the fenced queue processor; never a date/name append."""
    from .round_sheet_contract import column_name
    from .round_sheet_delivery import _rows

    rows = _rows(job, contract, snapshot)
    width = len(rows[0])
    title = "'" + contract.tab_title.replace("'", "''") + "'"
    range_ = f"{title}!A:{column_name(width)}"
    updates = None
    if job.dedup_action == "update":
        # Positions are fetched under the shared source lease, never persisted as
        # identity. Token/slot/complete snapshot was checked immediately before.
        data = _sheets_api_get(
            contract.scope.rsplit(":", 2)[0], f"{title}!A2:{column_name(width)}{snapshot.grid_rows}", identity=True
        )
        if not data or data.get("values") != snapshot.source_rows:
            raise ValueError("Source moved before token update")
        desired = {r[contract.participant_column - 1]: r for r in rows}
        updates = [
            (i + 2, desired[r[contract.participant_column - 1]], r)
            for i, r in enumerate(data["values"])
            if len(r) >= contract.round_column and r[contract.round_column - 1] == job.source_round_token
        ]
        if len(updates) != len(rows):
            raise ValueError("Mapped source token missing")
    return _sheets_identity_write(contract.scope.rsplit(":", 2)[0], range_, rows, updates=updates)


class SpreadsheetSyncService:
    """Service for syncing game data with Google Sheets."""

    def __init__(self, sheet_id: str = PRIMARY_SHEET_ID):
        self.sheet_id = sheet_id

    def get_all_rounds(self) -> list[RoundResult]:
        """Fetch all round results from the Details sheet."""
        data = _sheets_api_get(self.sheet_id, "Details!A2:F5000")
        if not data or "values" not in data:
            return []

        results = []
        for row in data["values"]:
            if len(row) < 4:
                continue

            try:
                result = RoundResult(
                    date=row[0] if len(row) > 0 else "",
                    group=row[1] if len(row) > 1 else "A",
                    member=row[2] if len(row) > 2 else "",
                    score=int(row[3]) if len(row) > 3 and row[3] else 0,
                    location=row[4] if len(row) > 4 else "Wing Point",
                    duration=row[5] if len(row) > 5 else None,
                )
                if result.date and result.member:
                    results.append(result)
            except (ValueError, IndexError) as e:
                logger.warning(f"Skipping invalid row: {row} - {e}")
                continue

        return results

    def get_rounds_by_date(self, date: str) -> list[RoundSummary]:
        """Get all rounds for a specific date, grouped by group letter."""
        all_results = self.get_all_rounds()

        # Filter by date
        date_results = [r for r in all_results if r.date == date]

        # Group by group letter
        groups: dict[str, list[RoundResult]] = {}
        for result in date_results:
            if result.group not in groups:
                groups[result.group] = []
            groups[result.group].append(result)

        # Build summaries
        summaries = []
        for group_letter, players in sorted(groups.items()):
            if players:
                summaries.append(
                    RoundSummary(
                        date=date,
                        group=group_letter,
                        location=players[0].location,
                        duration=players[0].duration,
                        players=players,
                    )
                )

        return summaries

    def get_player_history(self, member_name: str) -> list[RoundResult]:
        """Get all rounds for a specific player."""
        all_results = self.get_all_rounds()
        return [r for r in all_results if r.member.lower() == member_name.lower()]

    def get_leaderboard(self) -> list[dict[str, Any]]:
        """Fetch the current leaderboard from Dashboard sheet."""
        data = _sheets_api_get(self.sheet_id, "Dashboard!B3:F100")
        if not data or "values" not in data:
            return []

        leaderboard = []
        for i, row in enumerate(data["values"]):
            if len(row) < 5:
                continue

            try:
                # Skip header-like rows
                if row[0] == "Member" or not row[0]:
                    continue

                entry = {
                    "rank": i + 1,
                    "member": row[0],
                    "quarters": int(row[1].replace(",", "")) if row[1] else 0,
                    "average": int(row[2]) if row[2] else 0,
                    "rounds": int(row[3]) if row[3] else 0,
                    "qb": int(row[4].replace(",", "")) if row[4] else 0,
                }
                leaderboard.append(entry)
            except (ValueError, IndexError) as e:
                logger.warning(f"Skipping leaderboard row: {row} - {e}")
                continue

        return leaderboard

    def add_round_results(self, results: list[RoundResult]) -> bool:
        """Add new round results to the Details sheet.

        Args:
            results: List of RoundResult objects for all players in the round

        Returns:
            True if successful, False otherwise
        """
        # Unbound historical callers cannot bypass the UUID queue/Gate B.
        # Keep the public helper available but never fall back to name append.
        return False

    def format_date_for_sheet(self, dt: datetime) -> str:
        """Convert datetime to sheet format (DD-Mon)."""
        return dt.strftime("%-d-%b")

    def sync_completed_game(
        self,
        game_date: datetime,
        group: str,
        location: str,
        player_scores: dict[str, int],
        duration: str | None = None,
    ) -> bool:
        """Sync a completed game from the app to the spreadsheet.

        Args:
            game_date: Date of the game
            group: Group letter (A, B, C, D)
            location: Course name
            player_scores: Dict mapping player name to their score (quarters)
            duration: Optional game duration in HH:MM:SS format

        Returns:
            True if sync successful
        """
        date_str = self.format_date_for_sheet(game_date)

        results = [
            RoundResult(
                date=date_str,
                group=group,
                member=name,
                score=score,
                location=location,
                duration=duration,
            )
            for name, score in player_scores.items()
        ]

        return self.add_round_results(results)


# Singleton instance
_sync_service: SpreadsheetSyncService | None = None


def get_spreadsheet_sync_service() -> SpreadsheetSyncService:
    """Get the singleton spreadsheet sync service."""
    global _sync_service
    if _sync_service is None:
        _sync_service = SpreadsheetSyncService()
    return _sync_service


@dataclass
class ReconciliationResult:
    """Result of comparing two spreadsheets."""

    primary_only: list[RoundResult]  # Rounds only in primary (real) sheet
    writable_only: list[RoundResult]  # Rounds only in writable (app) sheet
    matched: int  # Count of matching rounds
    primary_total: int
    writable_total: int

    @property
    def is_synced(self) -> bool:
        return len(self.primary_only) == 0 and len(self.writable_only) == 0


class ReconciliationService:
    """Service for reconciling data between primary and writable spreadsheets.

    During the transition period, scores may be entered in either:
    - The primary spreadsheet (legacy manual entry)
    - The writable copy (via the app)

    This service helps identify discrepancies and sync them.
    """

    def __init__(self):
        self.primary = SpreadsheetSyncService(PRIMARY_SHEET_ID)
        self.writable = SpreadsheetSyncService(WRITABLE_SHEET_ID)

    def _round_key(self, r: RoundResult) -> str:
        """Create a unique key for a round result."""
        return f"{r.date}|{r.group}|{r.member}|{r.score}"

    def compare_sheets(self) -> ReconciliationResult:
        """Compare primary and writable sheets to find differences."""
        primary_rounds = self.primary.get_all_rounds()
        writable_rounds = self.writable.get_all_rounds()

        primary_keys = {self._round_key(r): r for r in primary_rounds}
        writable_keys = {self._round_key(r): r for r in writable_rounds}

        primary_only = [r for k, r in primary_keys.items() if k not in writable_keys]
        writable_only = [r for k, r in writable_keys.items() if k not in primary_keys]
        matched = len(set(primary_keys.keys()) & set(writable_keys.keys()))

        return ReconciliationResult(
            primary_only=primary_only,
            writable_only=writable_only,
            matched=matched,
            primary_total=len(primary_rounds),
            writable_total=len(writable_rounds),
        )

    def sync_primary_to_writable(self, dry_run: bool = True) -> dict[str, Any]:
        """Copy missing rounds from primary to writable sheet.

        Args:
            dry_run: If True, only report what would be synced without making changes.

        Returns:
            Summary of sync operation.
        """
        result = self.compare_sheets()

        if not result.primary_only:
            return {
                "status": "already_synced",
                "message": "Writable sheet already has all rounds from primary",
                "matched": result.matched,
            }

        if dry_run:
            return {
                "status": "dry_run",
                "message": f"Would copy {len(result.primary_only)} rounds from primary to writable",
                "rounds_to_copy": [
                    {
                        "date": r.date,
                        "group": r.group,
                        "member": r.member,
                        "score": r.score,
                    }
                    for r in result.primary_only
                ],
            }

        # Actually sync
        success = self.writable.add_round_results(result.primary_only)

        if success:
            return {
                "status": "success",
                "message": f"Copied {len(result.primary_only)} rounds from primary to writable",
                "rounds_copied": len(result.primary_only),
            }
        return {
            "status": "error",
            "message": "Failed to copy rounds to writable sheet",
        }

    def sync_writable_to_primary(self, dry_run: bool = True) -> dict[str, Any]:
        """Copy missing rounds from writable to primary sheet.

        NOTE: This requires write access to the primary sheet.

        Args:
            dry_run: If True, only report what would be synced.

        Returns:
            Summary of sync operation.
        """
        result = self.compare_sheets()

        if not result.writable_only:
            return {
                "status": "already_synced",
                "message": "Primary sheet already has all rounds from writable",
                "matched": result.matched,
            }

        if dry_run:
            return {
                "status": "dry_run",
                "message": f"Would copy {len(result.writable_only)} rounds from writable to primary",
                "rounds_to_copy": [
                    {
                        "date": r.date,
                        "group": r.group,
                        "member": r.member,
                        "score": r.score,
                    }
                    for r in result.writable_only
                ],
            }

        # Actually sync - this may fail if we don't have write access to primary
        success = self.primary.add_round_results(result.writable_only)

        if success:
            return {
                "status": "success",
                "message": f"Copied {len(result.writable_only)} rounds from writable to primary",
                "rounds_copied": len(result.writable_only),
            }
        return {
            "status": "error",
            "message": "Failed to copy rounds to primary sheet (may need write access)",
        }

    def get_sync_status(self) -> dict[str, Any]:
        """Get a summary of sync status between the two sheets."""
        result = self.compare_sheets()

        return {
            "is_synced": result.is_synced,
            "primary_sheet": {
                "id": PRIMARY_SHEET_ID,
                "total_rounds": result.primary_total,
                "unique_rounds": len(result.primary_only),
            },
            "writable_sheet": {
                "id": WRITABLE_SHEET_ID,
                "total_rounds": result.writable_total,
                "unique_rounds": len(result.writable_only),
            },
            "matched_rounds": result.matched,
            "primary_only_sample": [
                {"date": r.date, "member": r.member, "score": r.score} for r in result.primary_only[:5]
            ],
            "writable_only_sample": [
                {"date": r.date, "member": r.member, "score": r.score} for r in result.writable_only[:5]
            ],
        }


_reconciliation_service: ReconciliationService | None = None


def get_reconciliation_service() -> ReconciliationService:
    """Get the singleton reconciliation service."""
    global _reconciliation_service
    if _reconciliation_service is None:
        _reconciliation_service = ReconciliationService()
    return _reconciliation_service
