"""Build backend/app/data/historical_rounds.json from the season workbooks.

The workbooks are not in git. Pass a directory of .xlsx exports named
``2017-2018.xlsx`` through ``2025-2026.xlsx``. 2026-2027 is the live sheet
and is not part of the archive. Requires openpyxl.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from openpyxl import load_workbook

from app.services.historical_import import parse_details, parse_wide_season

SEASONS = (
    ("2017-2018", "wide", "2017-18 Spreadsheet (2)"),
    ("2018-2019", "wide", "2018-2019 Season"),
    ("2019-2020", "wide", "2019-2020 Season"),
    ("2020-2021", "details", "Details"),
    ("2021-2022", "details", "Details"),
    ("2022-2023", "details", "Details"),
    ("2023-2024", "details", "Details"),
    ("2024-2025", "details", "Details"),
    ("2025-2026", "details", "Details"),
)


def _rows(path: Path, tab: str) -> list[tuple]:
    book = load_workbook(path, data_only=True, read_only=True)
    sheet = book[tab]
    rows = [tuple(row) for row in sheet.iter_rows(values_only=True)]
    book.close()
    return rows


def main() -> None:
    folder = Path(sys.argv[1])
    combined: list[dict] = []
    seen: set[tuple] = set()
    for season, kind, tab in SEASONS:
        parsed = (
            parse_wide_season(_rows(folder / f"{season}.xlsx", tab), season=season)
            if kind == "wide"
            else parse_details(_rows(folder / f"{season}.xlsx", tab), season=season)
        )
        added = 0
        for row in parsed:
            key = (row["date"], row["member"].casefold(), row["score"])
            if key in seen:
                continue
            seen.add(key)
            combined.append(row)
            added += 1
        days = sorted({row["date"] for row in parsed})
        rounds = len({(row["date"], row["group"]) for row in parsed})
        print(f"{season}: rows {len(parsed)} kept {added} foursomes {rounds} {days[0]} .. {days[-1]}")
    destination = Path(__file__).resolve().parents[1] / "app" / "data" / "historical_rounds.json"
    destination.write_text(json.dumps(combined, separators=(",", ":")))
    print("wrote", destination, "rows", len(combined), "bytes", destination.stat().st_size)
    names = Counter(row["member"] for row in combined)
    print("names", len(names))
    for name, count in names.most_common(15):
        print(f"  {count:4} {name}")


if __name__ == "__main__":
    main()
