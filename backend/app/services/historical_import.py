"""Prior-season rounds from the league workbooks, kept off the live sheet.

The current season is the primary sheet. These rows use ``historical_sheet``
so the two-hour sheet refresh does not delete them, and a date on or after
the first primary-sheet round stays out of the current season.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import AppConfig, GamePlayerResult, GameRecord, GameStateModel, LegacyRound
from ..utils.time import utc_now

logger = logging.getLogger(__name__)

HISTORICAL_SOURCE = "historical_sheet"
ARCHIVE_PATH = Path(__file__).resolve().parents[1] / "data" / "historical_rounds.json"
# "Pigeons" is the old workbooks' running subtotal of the guest columns, never
# a player. It is skipped at parse time and scrubbed from stored rows.
SUBTOTAL_COLUMNS = {"pigeons"}
# Recorded app names that already map to a roster profile. Used only to avoid
# storing the same April 2026 result twice. Not applied to the archive itself.
_RECORDED_ALIASES = {
    "alan": "allen avery",
    "stuart": "stuart gano",
    "jeff": "jeff green",
    "gregg": "gregg colburn",
}


def played_on(value: object) -> date | None:
    """A real calendar date. Day-month text without a year is not one."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    for fmt, size in (("%Y-%m-%d", 10), ("%Y-%m-%d %H:%M:%S", 19)):
        try:
            return datetime.strptime(text[:size], fmt).date()
        except ValueError:
            continue
    return None


def whole_score(value: object) -> int | None:
    """Quarters, when the cell is a whole number. Blanks and fractions are not."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            value = float(text)
        except ValueError:
            return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _clean(value: object) -> str:
    return " ".join(str(value or "").split())


def _group_letter(index: int) -> str:
    letters = ""
    number = index
    while True:
        letters = chr(ord("A") + number % 26) + letters
        number = number // 26 - 1
        if number < 0:
            return letters


def parse_wide_season(rows: list[tuple], *, season: str) -> list[dict]:
    """One matrix row is one foursome. Player names are the header columns."""
    header = next((row for row in rows if row and _clean(row[0]).casefold() in {"totals avg date", "`"}), None)
    if header is None:
        return []
    names = [_clean(cell) for cell in header[1:]]
    parsed: list[dict] = []
    seen_on_day: dict[str, int] = {}
    for row in rows:
        played = played_on(row[0] if row else None)
        if played is None:
            continue
        day = played.isoformat()
        group = _group_letter(seen_on_day.get(day, 0))
        seen_on_day[day] = seen_on_day.get(day, 0) + 1
        for offset, name in enumerate(names):
            if not name or name.casefold() in SUBTOTAL_COLUMNS:
                continue
            score = whole_score(row[offset + 1] if offset + 1 < len(row) else None)
            if score is None:
                continue
            parsed.append(
                {"date": day, "group": group, "member": name, "score": score, "location": "", "season": season}
            )
    return parsed


def parse_details(rows: list[tuple], *, season: str) -> list[dict]:
    """Long form: Date, Group, Member, Score, Location."""
    header_index = next(
        (
            index
            for index, row in enumerate(rows)
            if {_clean(cell).casefold() for cell in row[:6]} >= {"date", "group", "member", "score"}
        ),
        None,
    )
    if header_index is None:
        return []
    labels = [_clean(cell).casefold() for cell in rows[header_index]]
    columns: dict[str, int] = {}
    for index, label in enumerate(labels):
        if label and label not in columns:
            columns[label] = index
    parsed = []
    for row in rows[header_index + 1 :]:
        played = played_on(row[columns["date"]] if columns["date"] < len(row) else None)
        score = whole_score(row[columns["score"]] if columns["score"] < len(row) else None)
        member = _clean(row[columns["member"]] if columns["member"] < len(row) else "")
        if played is None or score is None or not member or member.casefold() in SUBTOTAL_COLUMNS:
            continue
        group = _clean(row[columns["group"]] if columns["group"] < len(row) else "") or "A"
        location = ""
        if "location" in columns and columns["location"] < len(row):
            location = _clean(row[columns["location"]])
        parsed.append(
            {
                "date": played.isoformat(),
                "group": group,
                "member": member,
                "score": score,
                "location": location,
                "season": season,
            }
        )
    return _separate_balanced_foursomes(parsed)


def _separate_balanced_foursomes(rows: list[dict]) -> list[dict]:
    """Split a repeated group letter when each block of four sums to zero.

    A longer card whose first four happen to balance stays one game. That shape
    is a copied score, not a second foursome.
    """
    separated: list[dict] = []
    index = 0
    while index < len(rows):
        key = (rows[index]["date"], rows[index]["group"], rows[index]["location"])
        end = index + 1
        while end < len(rows) and (rows[end]["date"], rows[end]["group"], rows[end]["location"]) == key:
            end += 1
        block = rows[index:end]
        chunks = range(0, len(block), 4)
        balanced = (
            len(block) >= 8
            and len(block) % 4 == 0
            and all(sum(row["score"] for row in block[start : start + 4]) == 0 for start in chunks)
        )
        if not balanced:
            separated.extend(block)
        else:
            label = block[0]["group"]
            for chunk, start in enumerate(chunks):
                group = label if chunk == 0 else f"{label}{chunk + 1}"
                separated.extend({**row, "group": group} for row in block[start : start + 4])
        index = end
    return separated


def load_archive() -> list[dict]:
    if not ARCHIVE_PATH.is_file():
        return []
    return json.loads(ARCHIVE_PATH.read_text())


def _name_keys(member: str) -> set[str]:
    key = member.casefold()
    keys = {key}
    full = _RECORDED_ALIASES.get(key)
    if full:
        keys.add(full)
    for short, canonical in _RECORDED_ALIASES.items():
        if key == canonical:
            keys.add(short)
    return keys


def _payload_hash(rows: list[dict]) -> str:
    encoded = json.dumps(
        [[row["date"], row["group"], row["member"], row["score"], row["location"]] for row in rows],
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _duplicate(row: dict, existing: set[tuple[str, str, int]]) -> bool:
    return any((row["date"], key, row["score"]) in existing for key in _name_keys(row["member"]))


def _occupied(tx: Session) -> set[tuple[str, str, int]]:
    """Date, name, and score already stored outside the archive."""
    from .completed_game_service import round_played_at

    occupied: set[tuple[str, str, int]] = set()
    for row in tx.query(LegacyRound).filter(LegacyRound.source != HISTORICAL_SOURCE).all():
        if row.score is None:
            continue
        for key in _name_keys(row.member or ""):
            occupied.add((row.date, key, int(row.score)))
    results = (
        tx.query(GamePlayerResult, GameRecord, GameStateModel)
        .join(GameRecord, GamePlayerResult.game_record_id == GameRecord.id)
        .outerjoin(GameStateModel, GameStateModel.game_id == GameRecord.game_id)
        .filter(GameRecord.is_retracted.is_(False), GamePlayerResult.is_retracted.is_(False))
        .all()
    )
    for result, record, game in results:
        played = played_on(round_played_at(record, game))
        score = whole_score(result.total_earnings)
        if played is None or score is None:
            continue
        for key in _name_keys(result.player_name or ""):
            occupied.add((played.isoformat(), key, score))
    return occupied


def ensure_historical_rounds(db: Session) -> dict:
    """Reload the archive when the file or the eligible rows change. Leave every other source alone."""
    from sqlalchemy.orm import Session as SessionClass

    # The suite calls the sheet refresh constantly. Loading the archive there
    # would rewrite thousands of rows into the test database.
    if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("IMPORT_HISTORICAL_ROUNDS") != "1":
        return {"status": "skipped", "rows": 0}
    if not ARCHIVE_PATH.is_file():
        return {"status": "missing", "rows": 0}
    digest = hashlib.sha256(ARCHIVE_PATH.read_bytes()).hexdigest()
    engine = db.get_bind()
    with SessionClass(engine) as tx, tx.begin():
        from .round_identity import acquire_reconciliation_lock

        acquire_reconciliation_lock(tx)
        marker = tx.get(AppConfig, "historical_rounds")
        stored = (marker.value or {}) if marker is not None else {}
        start = tx.query(LegacyRound.date).filter(LegacyRound.source == "primary_sheet").all()
        season_start = min((row[0] for row in start if row[0]), default=None)
        occupied = _occupied(tx)
        incoming = [
            row
            for row in load_archive()
            if row["member"].strip().casefold() not in SUBTOTAL_COLUMNS
            and (season_start is None or row["date"] < season_start)
            and not _duplicate(row, occupied)
        ]
        # Scrub Pigeons rows stored by older imports. Only the archive source;
        # every other source is left alone. Idempotent.
        tx.query(LegacyRound).filter(
            LegacyRound.source == HISTORICAL_SOURCE,
            func.lower(func.trim(LegacyRound.member)) == "pigeons",
        ).delete(synchronize_session=False)
        payload = _payload_hash(incoming)
        if stored.get("payload_sha256") == payload:
            return {"status": "unchanged", "rows": int(stored.get("rows") or 0)}
        tx.query(LegacyRound).filter(LegacyRound.source == HISTORICAL_SOURCE).delete(synchronize_session=False)
        stamp = utc_now().isoformat()
        tx.add_all(
            LegacyRound(
                date=row["date"],
                group=row["group"],
                member=row["member"],
                score=row["score"],
                location=row["location"],
                source=HISTORICAL_SOURCE,
                status="attested",
                synced_at=stamp,
                created_at=stamp,
            )
            for row in incoming
        )
        value = {"sha256": digest, "payload_sha256": payload, "rows": len(incoming), "season_start": season_start}
        if marker is None:
            tx.add(AppConfig(name="historical_rounds", value=value))
        else:
            marker.value = value
    logger.info("Historical rounds loaded: %s", len(incoming))
    return {"status": "loaded", "rows": len(incoming)}
