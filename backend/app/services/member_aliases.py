"""Read-time links from a recorded name to one roster profile.

The 2026-04-09 app game stored first names. Each of those names occurs on that
game only. Alan is the recorded spelling of Allen Avery. Stuart, Jeff, and
Gregg are the only roster profiles with those first names. Sheet text is never
rewritten, so the sheet sync keeps the cell it read.

The prior-season archive uses a separate map. A short name is linked only when
the workbooks never record a different person with that name, and the roster
has one matching profile. Bare Jeff stays Jeff: 2017 has Jeff, Jeff Green, and
Jeff D'Amico as different columns. Bare Bill, Paul, Bob, Scott, Mike, X, Greg,
and Kyle stay as written for the same reason. Initials from the 2020-2021
workbook (Jeff G, Bill A, Paul R, Terry F, Steve S) match one last name, so
those do link.

The 2026-12 pass linked the remaining nicknames that survive the same check:
no two spellings of one person ever appear in the same game (date, group, and
location), each initial matches one roster last name, and the short form hands
off to the full name across season boundaries. Goldy is Mike Goldsberry, not
Katy: on 2018-01-14 Katy played group A while Goldy played group B, and Mike G
shares nine games with Mike M, so the two Mikes are different people. The
workbooks record only one Tyson, so bare Tyson links. Killegrew/Killigrew and
Pendleton/Pendelton are spelling drift; the roster keeps one of each. Bob S
hands off to Bob Silver, who has no roster profile yet, so that link activates
only when one exists.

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

# Archive spellings that progress into one roster profile and never share a
# season with a different person of the same name. Applied to historical_sheet
# only. The April aliases above are not in this map, so historical "Jeff"
# still does not become Jeff Green.
ARCHIVE_NAME_ALIASES = {
    "terry": "Terry Fuerst",
    "terry f": "Terry Fuerst",
    "vince": "Vince Lanza",
    "vince l": "Vince Lanza",
    "robby": "Robby Ackerley",
    "robby a": "Robby Ackerley",
    "steve s": "Steve Sutorius",
    "bill a": "Bill Ackerley",
    "paul r": "Paul Robinson",
    "jeff g": "Jeff Green",
    # Nicknames with one roster match, verified against the workbooks: the
    # short and full forms never share a game, and their date ranges hand off.
    "goldy": "Mike Goldsberry",
    "mike g": "Mike Goldsberry",
    "mike m": "Mike Morgan",
    "tyson": "Tyson Thielman",
    "tyson t": "Tyson Thielman",
    "dan anderson": "Daniel Anderson",
    # 2020-2021 workbook initials; each matches one roster last name.
    "kevin g": "Kevin Gent",
    "george j": "George Jage",
    "brian r": "Brian Rice",
    "doug m": "Doug McCombs",
    "tom c": "Tom Crowley",
    "allen a": "Allen Avery",
    "scott s": "Scott Stover",
    "tim m": "Tim Mcfadden",
    "greg l": "Greg Lockett",
    "dave g": "Dave Gruber",
    "bruce n": "Bruce Nitsche",
    "chip h": "Chip Halbert",
    "patrick h": "Patrick Hopp",
    "pete r": "Pete Raustein",
    "aaron j": "Aaron Jones",
    "andy p": "Andy Pendelton",
    "brian m": "Brian Moore",
    # Spelling drift; the roster keeps one spelling of each.
    "mike killegrew": "Mike Killigrew",
    "andy pendleton": "Andy Pendelton",
    "pete raustien": "Pete Raustein",
    # Hands off to Bob Silver, who is not on the roster yet; inert until then.
    "bob s": "Bob Silver",
}

# The writable copy of the sheet is retired. Old rows keep this source and
# live reads exclude them on purpose; nothing reads or writes that sheet now.
RETIRED_SHEET_SOURCE = "writable_sheet"
SHEET_SOURCES = {"primary_sheet", RETIRED_SHEET_SOURCE}


def alias_map_for(source: str | None) -> dict[str, str] | None:
    """Which read-time map applies to this source. None leaves the row unchanged.

    Archive spellings apply only to workbook rows. A canonical or app guest
    recorded as ``Terry`` with no profile stays unlinked. April app aliases
    still apply to those non-sheet reads.
    """
    if source == "historical_sheet":
        return ARCHIVE_NAME_ALIASES
    if source in SHEET_SOURCES:
        return None
    return RECORDED_NAME_ALIASES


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
    """Copy of ``rounds`` with read-time aliases applied. Sheet rows pass through."""
    index = load_alias_index(db)
    if not index:
        return list(rounds)
    aliased = []
    for row in rounds:
        alias_map = alias_map_for(getattr(row, "source", None))
        if not alias_map:
            aliased.append(row)
            continue
        # Only an explicit alias may attach a profile. A guest who shares a
        # roster member's display name keeps a null profile id.
        raw = (getattr(row, "member", None) or "").strip()
        key = raw.casefold()
        if index.get(key) is not None or key not in alias_map:
            aliased.append(row)
            continue
        target = alias_map[key]
        alias_id = index.get(target.casefold())
        current_id = getattr(row, "player_id", None)
        if alias_id is None or (current_id is not None and current_id != alias_id):
            aliased.append(row)
            continue
        player_id = current_id if current_id is not None else alias_id
        if target == row.member and player_id == current_id:
            aliased.append(row)
            continue
        aliased.append(replace(row, member=target, player_id=player_id))
    return aliased
