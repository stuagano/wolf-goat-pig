"""Characterization tests for the live scoring, betting and partnership rules."""

import pytest

from app.domain.game_types import BettingState, HoleState, Player, TeamFormation
from app.simplified_scoring import SimplifiedScoring
from app.wolf_goat_pig import WolfGoatPigGame


def make_game(count=4):
    game = WolfGoatPigGame.__new__(WolfGoatPigGame)
    ids = [f"p{i}" for i in range(1, count + 1)]
    game.players = [Player(id=pid, name=pid.upper(), handicap=float(i * 5)) for i, pid in enumerate(ids)]
    game.player_count = count
    game.current_hole = 1
    game.computer_players = {}
    game.hole_progression = None
    game.double_points_round = False
    game.annual_banquet = False
    game.vinnie_variation_start = None
    game.hoepfinger_start_hole = 17
    game.hole_states = {
        1: HoleState(
            hole_number=1,
            hitting_order=ids,
            teams=TeamFormation(type="pending", captain="p1"),
            betting=BettingState(base_wager=2, current_wager=2),
            shots_completed=dict.fromkeys(ids, False),
        )
    }
    return game


def partners(game):
    game.request_partner("p1", "p2")
    game.respond_to_partnership("p2", accept=True)
    return game.hole_states[1]


def scores(*values):
    return {f"p{i}": value for i, value in enumerate(values, 1)}


@pytest.mark.parametrize(
    ("hole_scores", "expected"),
    [
        (scores(3, 6, 4, 5), [2, 2, -2, -2]),
        (scores(6, 5, 4, 7), [-2, -2, 2, 2]),
        (scores(4, 6, 5, 4), [0, 0, 0, 0]),
    ],
)
def test_partners_scoring(hole_scores, expected):
    game = make_game()
    hole = partners(game)
    result = game.enter_hole_scores(hole_scores)
    assert result["points_changes"] == scores(*expected)
    assert [p.points for p in game.players] == expected
    assert hole.points_awarded == scores(*expected)
    assert result["halved"] is (expected == [0, 0, 0, 0])
    assert hole.betting.carry_over is result["halved"]


@pytest.mark.parametrize(
    ("hole_scores", "duncan", "expected"),
    [
        (scores(3, 4, 5, 6), False, [12, -4, -4, -4]),
        (scores(6, 4, 5, 6), False, [-12, 4, 4, 4]),
        (scores(4, 4, 5, 6), False, [0, 0, 0, 0]),
        (scores(3, 4, 5, 6), True, [18, -4, -4, -4]),
        (scores(6, 4, 5, 6), True, [-12, 6, 6, 6]),
        (scores(4, 4, 5, 6), True, [0, 0, 0, 0]),
    ],
)
def test_solo_scoring_and_duncan(hole_scores, duncan, expected):
    game = make_game()
    game.go_solo("p1", use_duncan=duncan)
    hole = game.hole_states[1]
    assert hole.betting.current_wager == 4
    assert hole.teams.opponents == ["p2", "p3", "p4"]
    assert game.players[0].solo_count == 1
    assert game.enter_hole_scores(hole_scores)["points_changes"] == scores(*expected)
    assert [p.points for p in game.players] == expected


@pytest.mark.parametrize("flags", [(False, False), (True, False), (False, True), (True, True)])
def test_karl_marx_distribution_and_multipliers(flags):
    game = make_game(5)
    hole = partners(game)
    assert hole.teams.team2 == ["p3", "p4", "p5"]
    for player, points in zip(game.players, [5, -5, 3, -3, 0]):
        player.points = points
    hole.betting.current_wager = 1
    hole.betting.duncan_invoked, hole.betting.tunkarri_invoked = flags

    # Two winners share three points; three losers share two points.
    # The players with more points receive or pay the remainders.
    hole.scores = scores(3, 5, 4, 5, 6)
    result = game._calculate_hole_points(hole)
    expected = [3, 1, -1, 0, -1] if any(flags) else [2, 1, -1, 0, -1]
    assert result["points_changes"] == scores(*expected)


@pytest.mark.parametrize(
    ("solo", "offerer", "expected"),
    [
        (False, "p1", [2, 2, -2, -2]),
        (False, "p3", [-2, -2, 2, 2]),
        (True, "p1", [12, -4, -4, -4]),
        (True, "p3", [-12, 4, 4, 4]),
    ],
)
def test_declined_double_awards_offering_side(solo, offerer, expected):
    game = make_game()
    if solo:
        game.go_solo("p1", use_duncan=True)
    else:
        partners(game)
    game.offer_double(offerer)
    result = game.respond_to_double("team2", accept=False)
    assert result["status"] == "double_declined"
    assert result["points_changes"] == scores(*expected)
    assert game.hole_states[1].betting.doubled is False


def test_accepted_doubles_and_float():
    game = make_game()
    hole = partners(game)
    game.invoke_float("p1")
    assert hole.betting.current_wager == 4
    with pytest.raises(ValueError, match="already used"):
        game.invoke_float("p1")

    for expected in (8, 16, 32, 64):
        game.offer_double("p1")
        with pytest.raises(ValueError, match="already been doubled"):
            game.offer_double("p3")
        game.respond_to_double("team2", accept=True)
        assert hole.betting.current_wager == expected

    assert game.enter_hole_scores(scores(3, 5, 4, 5))["points_changes"] == scores(64, 64, -64, -64)


@pytest.mark.parametrize("closed", ["wagering_closed", "balls_in_hole"])
def test_double_rejected_when_betting_closed(closed):
    game = make_game()
    with pytest.raises(ValueError, match="Partnership must be formed"):
        game.offer_double("p1")
    hole = partners(game)
    setattr(hole, closed, True if closed == "wagering_closed" else ["p1"])
    with pytest.raises(ValueError, match="Cannot offer double"):
        game.offer_double("p1")
    assert hole.betting.doubled is False


def test_ackerley_gambit():
    game = make_game()
    hole = partners(game)
    game.offer_double("p1")
    result = game.respond_to_double("team2", accept=True, gambit_players=["p3"])
    assert result["status"] == "ackerley_gambit"
    assert hole.betting.current_wager == 4
    assert hole.betting.ackerley_gambit == {"opt_out": [], "opt_in": ["p3"]}


@pytest.mark.parametrize(("wager", "expected"), [(2, 4), (0, 1)])
def test_halved_hole_carryover(wager, expected):
    game = make_game()
    hole = partners(game)
    hole.betting.current_wager = wager
    game.enter_hole_scores(scores(4, 5, 4, 5))
    assert game._calculate_base_wager(2) == expected
    hole.betting.carry_over = False
    assert game._calculate_base_wager(2) == 1


def test_partnership_acceptance_and_decline():
    game = make_game()
    hole = partners(game)
    assert (hole.teams.type, hole.teams.team1, hole.teams.team2) == ("partners", ["p1", "p2"], ["p3", "p4"])
    assert hole.teams.pending_request is None
    assert hole.betting.current_wager == 2

    game = make_game()
    game.request_partner("p1", "p2")
    with pytest.raises(ValueError, match="No pending partnership"):
        game.respond_to_partnership("p3", accept=True)
    game.respond_to_partnership("p2", accept=False)
    hole = game.hole_states[1]
    assert (hole.teams.type, hole.teams.solo_player, hole.teams.opponents) == ("solo", "p1", ["p2", "p3", "p4"])
    assert hole.betting.current_wager == 4
    assert game.players[0].solo_count == 1


@pytest.mark.parametrize(
    ("captain", "partner", "deadline"),
    [
        ("p1", "p1", False),
        ("p2", "p3", False),
        ("p1", "unknown", False),
        ("p1", "p2", True),
    ],
)
def test_invalid_partnership_requests(captain, partner, deadline):
    game = make_game()
    hole = game.hole_states[1]
    hole.partnership_deadline_passed = deadline
    with pytest.raises(ValueError):
        game.request_partner(captain, partner)
    assert hole.teams.pending_request is None


def test_partner_availability_and_solo_restrictions():
    game = make_game()
    hole = game.hole_states[1]
    assert [p["player_id"] for p in game._get_available_partners("p1")] == ["p2", "p3", "p4"]
    hole.shots_completed["p3"] = True
    assert [p["player_id"] for p in game._get_available_partners("p1")] == ["p3"]
    with pytest.raises(ValueError, match="no longer eligible"):
        game.request_partner("p1", "p2")
    with pytest.raises(ValueError, match="Only the captain"):
        game.go_solo("p2")

    hole.partnership_deadline_passed = True
    with pytest.raises(ValueError, match="Cannot invoke The Duncan"):
        game.go_solo("p1", use_duncan=True)
    game.go_solo("p1")
    assert hole.teams.type == "solo"


def test_missing_scores_raise():
    game = make_game()
    partners(game)
    with pytest.raises(ValueError, match="Score missing"):
        game.enter_hole_scores({"p1": 3})


def test_simplified_scoring_keeps_its_own_distribution():
    game = SimplifiedScoring([{"id": f"p{i}", "name": f"P{i}"} for i in range(1, 6)])
    result = game.enter_hole_scores(
        1,
        scores(3, 5, 4, 5, 6),
        {"type": "partners", "team1": ["p1", "p2"], "team2": ["p3", "p4", "p5"]},
        wager=1,
    )
    assert result["points_changes"] == scores(1, 1, -1, -1, -1)
    solo = game.enter_hole_scores(2, scores(3, 4, 5, 6, 7), {"type": "solo", "solo_player": "p1"}, wager=2)
    assert solo["points_changes"] == scores(8, -2, -2, -2, -2)
    assert "error" in game.enter_hole_scores(3, {}, {"type": "partners"})
