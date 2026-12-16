"""Unit tests for scorecard-agent zero-sum imbalance flags."""

from __future__ import annotations

import json
from pathlib import Path

from app.zero_sum_flags import build_zero_sum_flags, signed_cell_value

EXAMPLES = Path(__file__).resolve().parents[1] / "app" / "data" / "scorecard_examples"
LIVE_DATA = (
    Path(__file__).resolve().parents[2] / "backend" / "tests" / "live" / "data"
)


def _players(*names: str) -> list[dict]:
    return [{"name": n, "confidence": 1.0} for n in names]


def _rt(pi: int, hole: int, value: float, *, circled: bool = False) -> dict:
    return {
        "player_index": pi,
        "hole": hole,
        "value": value,
        "is_circled": circled,
        "confidence": 1.0,
    }


def test_signed_cell_value_handles_both_representations():
    assert signed_cell_value({"value": 40, "is_circled": True}) == -40
    assert signed_cell_value({"value": -40, "is_circled": True}) == -40
    assert signed_cell_value({"value": 40, "is_circled": False}) == 40


def test_blank_column_is_valid_carry():
    players = _players("A", "B")
    totals = [
        _rt(0, 1, 10),
        _rt(1, 1, -10),
        _rt(0, 3, 20),
        _rt(1, 3, -20),
    ]
    assert build_zero_sum_flags(players, totals, min_hole=1, max_hole=3) == []


def test_carried_forward_imbalance_reported_once():
    players = _players("SS", "CK")
    totals = [
        _rt(0, 1, 100),
        _rt(1, 1, -100),
        _rt(0, 2, 104),
        _rt(1, 2, -100),
        _rt(0, 3, 90),
        _rt(1, 3, -86),
    ]
    holes = [f["hole"] for f in build_zero_sum_flags(players, totals, min_hole=1, max_hole=3)]
    assert 2 in holes
    assert 3 not in holes


def test_5man_back_nine_flags_ss_h16_and_bh_h18():
    data = json.loads((LIVE_DATA / "scorecard_5man_001_back_nine_ground_truth.json").read_text())
    flags = build_zero_sum_flags(data["players"], data["running_totals"], min_hole=10, max_hole=18)
    holes = sorted({f["hole"] for f in flags})
    assert holes == [16, 18]
    assert flags[0]["hole"] == 16 or any(f["hole"] == 16 and f["player_name"] == "SS" for f in flags)
    h16 = next(f for f in flags if f["hole"] == 16)
    assert h16["player_name"] == "SS"
    assert h16["suggested_value"] == 182
    h18 = next(f for f in flags if f["hole"] == 18)
    assert h18["kind"] == "blank_cell"
    assert h18["player_name"] == "BH"
    assert h18["suggested_value"] == 168


def test_example_001_back_nine_passes_clean():
    data = json.loads((EXAMPLES / "example_001_back_nine_ground_truth.json").read_text())
    assert build_zero_sum_flags(data["players"], data["running_totals"], min_hole=10, max_hole=18) == []


def test_load_reference_examples_ignores_back_nine_only_json():
    from app.extract import load_reference_examples

    examples = load_reference_examples()
    assert len(examples) >= 1
    for _bytes, _mime, gt_text in examples:
        data = json.loads(gt_text)
        # Back-nine-only keys have holes_covered; image-paired ground truth does not.
        assert "holes_covered" not in data
