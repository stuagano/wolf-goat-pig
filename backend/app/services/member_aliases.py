"""Read-time links from a recorded app name to one roster profile.

The 2026-04-09 app game stored first names. Each of those names occurs on that
game only. Alan is the recorded spelling of Allen Avery. Stuart, Jeff, and
Gregg are the only roster profiles with those first names. Sheet text is never
rewritten, so the sheet sync keeps the cell it read.

A recorded name that is already its own profile, or an alias whose target is
missing or claimed by two profiles, stays as recorded. A row that already
points at a different profile is left alone.
"""

from dataclasses import replace

from sqlalchemy.orm import Session

from ..models import PlayerProfile
from .player_name_index import profile_ids_by_member

# casefold(recorded name) -> roster name. Not a general first-name matcher.
RECORDED_NAME_ALIASES = {
    "alan": "Allen Avery",
    "stuart": "Stuart Gano",
    "jeff": "Jeff Green",
    "gregg": "Gregg Colburn",
}

SHEET_SOURCES = {"primary_sheet", "writable_sheet"}
# Prior-season archive rows keep the name written in that workbook. "Jeff" there
# is not the April 2026 app-game alias for Jeff Green.
PASSTHROUGH_SOURCES = SHEET_SOURCES | {"historical_sheet"}


def load_alias_index(db: Session) -> dict[str, int] | None:
    """Profile index, or None when this session cannot answer (mocks, closed tx)."""
    try:
        rows = db.query(PlayerProfile.id, PlayerProfile.name, PlayerProfile.legacy_name).all()
    except Exception:
        return None
    if not isinstance(rows, list):
        return None
    return profile_ids_by_member(db)


def resolve_recorded_name(member: str | None, index: dict[str, int]) -> tuple[str, int | None]:
    """Return the roster name and profile id for a recorded member string."""
    raw = (member or "").strip()
    key = raw.casefold()
    direct = index.get(key)
    if direct is not None or key not in RECORDED_NAME_ALIASES:
        return raw, direct
    target_id = index.get(RECORDED_NAME_ALIASES[key].casefold())
    if target_id is None:
        return raw, None
    return RECORDED_NAME_ALIASES[key], target_id


def apply_recorded_aliases(rounds: list, db: Session) -> list:
    """Copy of ``rounds`` with app-only aliases applied. Sheet rows pass through."""
    index = load_alias_index(db)
    if not index:
        return list(rounds)
    aliased = []
    for row in rounds:
        if getattr(row, "source", None) in PASSTHROUGH_SOURCES:
            aliased.append(row)
            continue
        # Only an explicit alias may attach a profile. A guest who shares a
        # roster member's display name keeps a null profile id.
        raw = (getattr(row, "member", None) or "").strip()
        key = raw.casefold()
        if index.get(key) is not None or key not in RECORDED_NAME_ALIASES:
            aliased.append(row)
            continue
        member, alias_id = resolve_recorded_name(raw, index)
        current_id = getattr(row, "player_id", None)
        if alias_id is None or (current_id is not None and current_id != alias_id):
            aliased.append(row)
            continue
        player_id = current_id if current_id is not None else alias_id
        if member == row.member and player_id == current_id:
            aliased.append(row)
            continue
        aliased.append(replace(row, member=member, player_id=player_id))
    return aliased
