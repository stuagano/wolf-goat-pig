"""Unit tests for scorecard zero-sum imbalance flags."""

from __future__ import annotations

import json
from pathlib import Path

from app.services.zero_sum_flags import build_zero_sum_flags, signed_cell_value

LIVE_DATA = Path(__file__).resolve().parents[2] / "live" / "data"
AGENT_EXAMPLES = Path(__file__).resolve().parents[4] / "scorecard-agent" / "app" / "data" / "scorecard_examples"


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
    assert signed_cell_value({"value": -40, "is_circled": False}) == -40
    assert signed_cell_value(None) is None


def test_blank_column_is_valid_carry():
    players = _players("A", "B")
    totals = [
        _rt(0, 1, 10),
        _rt(1, 1, -10),
        # hole 2 entirely missing = carry
        _rt(0, 3, 20),
        _rt(1, 3, -20),
    ]
    flags = build_zero_sum_flags(players, totals, min_hole=1, max_hole=3)
    assert flags == []


def test_dash_recorded_as_zero_is_valid():
    players = _players("A", "B")
    totals = [
        _rt(0, 1, 32),
        _rt(1, 1, -32),
        _rt(0, 2, 0),  # dash = even
        _rt(1, 2, 0),
    ]
    flags = build_zero_sum_flags(players, totals, min_hole=1, max_hole=2)
    assert flags == []


def test_uneven_split_is_valid():
    """3/2 odds: deltas +60,+60,-90,-30 sum to 0."""
    players = _players("A", "B", "C", "D")
    totals = [
        _rt(0, 1, 0),
        _rt(1, 1, 0),
        _rt(2, 1, 0),
        _rt(3, 1, 0),
        _rt(0, 2, 60),
        _rt(1, 2, 60),
        _rt(2, 2, 90, circled=True),
        _rt(3, 2, 30, circled=True),
    ]
    flags = build_zero_sum_flags(players, totals, min_hole=1, max_hole=2)
    assert flags == []


def test_blank_single_player_suggests_balancing_value():
    players = _players("CK", "SS", "BH")
    totals = [
        _rt(0, 1, 10),
        _rt(1, 1, -10),
        _rt(2, 1, 0),
        _rt(0, 2, 50),  # +40
        _rt(1, 2, -30),  # -20
        # BH missing; off_by with carry 0 = +20; suggested BH = 0 - 20 = -20
    ]
    flags = build_zero_sum_flags(players, totals, min_hole=1, max_hole=2)
    assert len(flags) >= 1
    blank = next(f for f in flags if f["kind"] == "blank_cell")
    assert blank["hole"] == 2
    assert blank["player_index"] == 2
    assert blank["player_name"] == "BH"
    assert blank["suggested_value"] == -20
    assert blank["suggested_is_circled"] is True
    assert "blank" in blank["message"].lower()
    assert "BH" in blank["message"]


def test_single_player_mismatch_suggests_corrected_value():
    players = _players("SS", "CK")
    totals = [
        _rt(0, 1, 182),
        _rt(1, 1, -182),
        _rt(0, 2, 186),  # +4 alone
        _rt(1, 2, -182),  # no change
    ]
    flags = build_zero_sum_flags(players, totals, min_hole=1, max_hole=2)
    assert flags
    top = flags[0]
    assert top["hole"] == 2
    assert top["kind"] == "single_player"
    assert top["player_index"] == 0
    assert top["off_by"] == 4
    assert top["suggested_value"] == 182
    assert "182" in top["message"]
    assert "186" in top["message"]


def test_sign_flip_preferred_when_it_fixes():
    players = _players("A", "B")
    totals = [
        _rt(0, 1, 10),
        _rt(1, 1, -10),
        # A written +20 but should be circled (-20); B at +20 balances when flipped.
        _rt(0, 2, 20, circled=False),
        _rt(1, 2, 20),
    ]
    flags = build_zero_sum_flags(players, totals, min_hole=1, max_hole=2)
    assert flags
    assert flags[0]["kind"] == "sign_flip"
    assert flags[0]["player_index"] == 0
    assert flags[0]["suggested_value"] == -20
    assert flags[0]["suggested_is_circled"] is True
    assert "circle" in flags[0]["message"].lower()


def test_carried_forward_imbalance_reported_once():
    players = _players("SS", "CK")
    totals = [
        _rt(0, 1, 100),
        _rt(1, 1, -100),
        _rt(0, 2, 104),  # +4 error
        _rt(1, 2, -100),
        _rt(0, 3, 90),  # -14
        _rt(1, 3, -86),  # +14 — deltas sum 0, absolute still +4
    ]
    flags = build_zero_sum_flags(players, totals, min_hole=1, max_hole=3)
    holes = [f["hole"] for f in flags]
    assert 2 in holes
    assert 3 not in holes


def test_unexplained_lists_changed_players():
    players = _players("A", "B", "C")
    totals = [
        _rt(0, 1, 0),
        _rt(1, 1, 0),
        _rt(2, 1, 0),
        _rt(0, 2, 10),
        _rt(1, 2, 20),
        _rt(2, 2, -5),  # off by +25; three changes, no single fix via sign
    ]
    flags = build_zero_sum_flags(players, totals, min_hole=1, max_hole=2)
    assert flags
    # Best may be single_player for someone; if multiple changed equally,
    # we still flag. Ensure message mentions off_by.
    assert any(abs(f["off_by"] - 25) < 0.1 for f in flags)


def _load_key(path: Path) -> dict:
    return json.loads(path.read_text())


def test_5man_back_nine_flags_ss_h16_and_bh_h18():
    data = _load_key(LIVE_DATA / "scorecard_5man_001_back_nine_ground_truth.json")
    flags = build_zero_sum_flags(data["players"], data["running_totals"], min_hole=10, max_hole=18)
    holes = sorted({f["hole"] for f in flags})
    assert holes == [16, 18]

    h16 = [f for f in flags if f["hole"] == 16]
    assert h16[0]["player_name"] == "SS"
    assert h16[0]["kind"] == "single_player"
    assert h16[0]["suggested_value"] == 182
    assert h16[0]["off_by"] == 4

    h18 = [f for f in flags if f["hole"] == 18]
    assert h18[0]["kind"] == "blank_cell"
    assert h18[0]["player_name"] == "BH"
    assert h18[0]["suggested_value"] == 168
    assert h18[0]["suggested_is_circled"] is False


def test_4man_back_nine_passes_clean():
    data = _load_key(LIVE_DATA / "scorecard_4man_002_back_nine_ground_truth.json")
    flags = build_zero_sum_flags(data["players"], data["running_totals"], min_hole=10, max_hole=18)
    assert flags == []


def test_example_001_back_nine_passes_clean():
    data = _load_key(AGENT_EXAMPLES / "example_001_back_nine_ground_truth.json")
    flags = build_zero_sum_flags(data["players"], data["running_totals"], min_hole=10, max_hole=18)
    assert flags == []


def test_shaped_negative_values_still_work():
    """After shape_extraction, circled values are already negative."""
    players = _players("SS", "CK")
    totals = [
        {"player_index": 0, "hole": 1, "value": 182, "is_circled": False},
        {"player_index": 1, "hole": 1, "value": -182, "is_circled": True},
        {"player_index": 0, "hole": 2, "value": 186, "is_circled": False},
        {"player_index": 1, "hole": 2, "value": -182, "is_circled": True},
    ]
    flags = build_zero_sum_flags(players, totals, min_hole=1, max_hole=2)
    assert flags[0]["suggested_value"] == 182
