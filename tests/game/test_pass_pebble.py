import random
from collections import Counter

import pytest

from app.game.base import LateJoin
from app.game.pass_pebble import (
    MAX_PASSES_TO_WIN,
    MIN_PASSES_TO_WIN,
    SKIP_CHANCE,
    PassThePebbleGame,
)
from tests.conftest import NoSurprises, ScriptedRolls


def make_game(players, size=None, rng=None, late_join=LateJoin.NEXT_ROUND):
    """Return a started game. Takes a list of client IDs, with None for empty seats."""
    game = PassThePebbleGame(
        size or len(players), rng=rng or NoSurprises(), late_join=late_join
    )
    for i, client_id in enumerate(players):
        game.players[i].client_id = client_id
    game.start_game()
    return game


def test_pass_pebble__init():
    game = PassThePebbleGame(1)
    assert len(game.players) == 1
    assert not game.is_started


def test_pass_pebble__public_state():
    game = make_game(["foo"])
    assert game.get_public_state() == {
        "current_holder_index": 0,
        "round_number": 1,
        "pass_count": 0,
        "passes_to_win": 5,
        "last_skips": 0,
        "rounds_won": {0: 0},
        "is_round_over": False,
    }


def test_pass_pebble__private_state__non_player():
    game = make_game(["foo"])
    want: dict[str, dict[str, None]] = {"available_actions": {}}
    assert game.get_private_state("bar") == want


def test_pass_pebble__no_actions_before_start():
    game = PassThePebbleGame(1)
    game.players[0].client_id = "foo"
    assert game.get_private_state("foo") == {"available_actions": {}}
    with pytest.raises(ValueError, match="Not your turn!"):
        game.submit_action("foo", {"action": "pass"})


def test_pass_pebble__start_game__no_players__exception():
    game = PassThePebbleGame(1)
    with pytest.raises(ValueError, match="Cannot start a round with no players"):
        game.start_game()
    assert not game.is_started
    assert game.round_number == 0


def test_pass_pebble__start_game__success():
    game = make_game(["foo"])
    assert game.is_started
    assert game.round_number == 1


def test_pass_pebble__start_game__only_seated_players_can_start():
    for seed in range(50):
        game = make_game([None, "bar", None, "baz"], rng=random.Random(seed))
        assert game.current_index in (1, 3)


def test_pass_pebble__rounds_randomize_starter_and_target():
    game = make_game(["foo", "bar", "baz"], rng=random.Random(1))
    starters, targets = set(), set()
    for _ in range(500):
        game.start_next_round()
        starters.add(game.current_index)
        targets.add(game.passes_to_win)
    assert starters == {0, 1, 2}
    assert targets == set(range(MIN_PASSES_TO_WIN, MAX_PASSES_TO_WIN + 1))


def test_pass_pebble__passes_to_win_range():
    assert (MIN_PASSES_TO_WIN, MAX_PASSES_TO_WIN) == (3, 10)


@pytest.mark.parametrize("current_index", [0, 1])
@pytest.mark.parametrize("client_id", ["nobody", "foo", "bar"])
def test_pass_pebble_get_available_actions(client_id, current_index):
    my_turn = (client_id, current_index) in (("foo", 0), ("bar", 1))
    game = make_game(["foo", "bar"])
    game.current_index = current_index
    assert game._get_available_actions(client_id) == ({"pass": None} if my_turn else {})


def test_pass_pebble__submit_action__out_of_turn__raises():
    game = make_game(["foo"])
    with pytest.raises(ValueError, match="Not your turn!"):
        game.submit_action("bar", {"action": "pass"})


def test_pass_pebble__submit_action__invalid__raises():
    game = make_game(["foo"])
    with pytest.raises(ValueError, match="Invalid action"):
        game.submit_action("foo", {"action": "pass_out"})


@pytest.mark.parametrize("game_size", [3, 4, 5])
@pytest.mark.parametrize(
    "players,next_index",
    [
        (["foo"], 0),
        (["foo", "bar"], 1),
        (["foo", "bar", "baz"], 1),
    ],
)
def test_pass_pebble__submit_action__pass__increments_count_and_turn(
    players, next_index, game_size
):
    game = make_game(players, size=game_size)
    assert game.current_index == 0
    game.submit_action("foo", {"action": "pass"})
    assert game.current_index == next_index
    assert game.pass_count == 1
    assert game.last_skips == 0


def test_pass_pebble__skip__advances_without_counting():
    game = make_game(["foo", "bar", "baz"], rng=ScriptedRolls(SKIP_CHANCE - 0.01))
    game.submit_action("foo", {"action": "pass"})
    assert game.current_index == 2
    assert game.pass_count == 1
    assert game.last_skips == 1


def test_pass_pebble__skip__exactly_at_chance_does_not_skip():
    game = make_game(["foo", "bar", "baz"], rng=ScriptedRolls(SKIP_CHANCE))
    game.submit_action("foo", {"action": "pass"})
    assert game.current_index == 1
    assert game.last_skips == 0


def test_pass_pebble__skip__chains_and_wraps_around_the_table():
    game = make_game(["foo", "bar", "baz"], rng=ScriptedRolls(0.1, 0.1, 0.1, 0.1))
    game.submit_action("foo", {"action": "pass"})
    # One pass plus four skips: 0 -> 1 -> 2 -> 0 -> 1 -> 2.
    assert game.current_index == 2
    assert game.pass_count == 1
    assert game.last_skips == 4


def test_pass_pebble__skip__ignores_empty_seats():
    game = make_game(["foo", None, "baz", None], rng=ScriptedRolls(0.1))
    game.submit_action("foo", {"action": "pass"})
    # One pass plus one skip: 0 -> 2 -> 0.
    assert game.current_index == 0
    assert game.last_skips == 1


def test_pass_pebble__skip__count_resets_on_next_pass():
    game = make_game(["foo", "bar", "baz"], rng=ScriptedRolls(0.1, 0.99, 0.99))
    game.submit_action("foo", {"action": "pass"})
    assert game.last_skips == 1
    game.submit_action("baz", {"action": "pass"})
    assert game.last_skips == 0


def test_pass_pebble__skip__rate_is_about_a_quarter():
    game = make_game(["foo", "bar"], rng=random.Random(7))
    skips: Counter = Counter()
    trials = 20_000
    for _ in range(trials):
        game.start_next_round()
        game.passes_to_win = 2
        game.take_default_action()
        skips[game.last_skips] += 1
    assert skips[0] / trials == pytest.approx(1 - SKIP_CHANCE, abs=0.02)
    assert skips[1] / trials == pytest.approx(SKIP_CHANCE * (1 - SKIP_CHANCE), abs=0.02)
    assert skips[2] > 0


def test_pass_pebble__winning_pass__records_winner_and_stops():
    game = make_game(["foo", "bar"], rng=ScriptedRolls(0.1))
    game.current_index = 1
    game.pass_count = 4

    game.submit_action("bar", {"action": "pass"})

    assert game.is_round_over()
    assert game.current_index == 1  # The winning pass doesn't move or skip.
    assert game.get_round_result() == {"winner": "Player 1", "slot": 1}
    assert game.rounds_won == {0: 0, 1: 1}
    assert game.get_private_state("bar") == {"available_actions": {}}


def test_pass_pebble__round_result__empty_during_round():
    game = make_game(["foo"])
    assert game.get_round_result() == {}


def test_pass_pebble__game_never_ends_by_itself():
    game = make_game(["foo"])
    game.pass_count = 4
    game.submit_action("foo", {"action": "pass"})
    assert game.is_round_over()
    assert not game.is_game_over()
    assert game.get_final_result() == {}


def test_pass_pebble__next_round__resets_round_but_keeps_scores():
    game = make_game(["foo", "bar"])
    game.pass_count = 4
    game.submit_action("foo", {"action": "pass"})

    game.start_next_round()

    assert game.round_number == 2
    assert game.pass_count == 0
    assert game.last_skips == 0
    assert not game.is_round_over()
    assert game.rounds_won == {0: 1, 1: 0}


def test_pass_pebble__next_round__abandoned_round_scores_nothing():
    game = make_game(["foo", "bar"])
    game.submit_action("foo", {"action": "pass"})
    game.start_next_round()
    assert game.rounds_won == {0: 0, 1: 0}


def test_pass_pebble__next_round__no_players__leaves_round_untouched():
    game = make_game(["foo"])
    game.players[0].client_id = None
    with pytest.raises(ValueError, match="no players"):
        game.start_next_round()
    assert game.round_number == 1


def test_pass_pebble__score_stays_with_the_seat():
    game = make_game(["foo", "bar"])
    game.pass_count = 4
    game.submit_action("foo", {"action": "pass"})
    game.players[0].client_id = "someone-new"
    game.start_next_round()
    assert game.rounds_won[0] == 1


def test_pass_pebble__default_action__absent_player_passes():
    game = make_game(["foo", "bar"])
    game.take_default_action()
    assert game.current_index == 1
    assert game.pass_count == 1


def test_pass_pebble__default_action__absent_player_can_win():
    game = make_game(["foo", "bar"])
    game.pass_count = 4
    game.take_default_action()
    assert game.get_round_result()["slot"] == 0


def test_pass_pebble__default_action__vacant_seat_moves_on_without_counting():
    game = make_game(["foo", "bar"])
    game.players[0].client_id = None
    game.pass_count = 4

    game.take_default_action()

    assert game.current_index == 1
    assert game.pass_count == 4
    assert not game.is_round_over()


def test_pass_pebble__default_action__no_players_remain():
    game = make_game(["foo"])
    game.players[0].client_id = None
    with pytest.raises(ValueError, match="No players!"):
        game.take_default_action()


def claim(game, slot, client_id):
    game.players[slot].client_id = client_id
    game.on_seat_claimed(slot)


def test_late_join__defaults_to_next_round():
    assert PassThePebbleGame(2).late_join == LateJoin.NEXT_ROUND


def test_late_join__next_round__skips_newcomer_until_next_round():
    game = make_game(["foo", "bar", None])
    claim(game, 2, "baz")

    assert not game.is_seat_in_round(2)
    game.submit_action("foo", {"action": "pass"})
    assert game.get_current_player() == "bar"
    game.submit_action("bar", {"action": "pass"})
    assert game.get_current_player() == "foo"

    game.start_next_round()
    assert game.is_seat_in_round(2)
    game.submit_action("foo", {"action": "pass"})
    game.submit_action("bar", {"action": "pass"})
    assert game.get_current_player() == "baz"


def test_late_join__next_round__newcomer_can_be_picked_to_start_next_round():
    game = make_game([None, "bar"], rng=random.Random(1))
    claim(game, 0, "foo")
    starters = set()
    for _ in range(50):
        game.start_next_round()
        starters.add(game.current_index)
    assert starters == {0, 1}


def test_late_join__next_round__skips_ignore_newcomer():
    game = make_game(["foo", "bar", None], rng=ScriptedRolls(0.1))
    claim(game, 2, "baz")
    game.submit_action("foo", {"action": "pass"})
    # One pass plus one skip, without stopping at slot 2: 0 -> 1 -> 0.
    assert game.current_index == 0


def test_late_join__next_round__taking_a_vacated_seat_means_waiting():
    game = make_game(["foo", "bar", "baz"])
    game.players[1].client_id = None
    claim(game, 1, "new")

    assert not game.is_seat_in_round(1)
    game.submit_action("foo", {"action": "pass"})
    assert game.get_current_player() == "baz"


def test_late_join__next_round__retaking_the_current_seat_does_not_give_the_turn():
    game = make_game(["foo", "bar"])
    game.players[0].client_id = None
    claim(game, 0, "new")

    assert game.get_current_player() is None
    assert game.get_private_state("new") == {"available_actions": {}}
    with pytest.raises(ValueError, match="Not your turn!"):
        game.submit_action("new", {"action": "pass"})

    game.take_default_action()
    assert game.get_current_player() == "bar"
    assert game.pass_count == 0


def test_late_join__immediately__retaking_the_current_seat_gives_the_turn():
    game = make_game(["foo", "bar"], late_join=LateJoin.IMMEDIATELY)
    game.players[0].client_id = None
    claim(game, 0, "new")
    assert game.get_current_player() == "new"


def test_late_join__immediately__enters_turn_order():
    game = make_game(["foo", "bar", None], late_join=LateJoin.IMMEDIATELY)
    claim(game, 2, "baz")

    assert game.is_seat_in_round(2)
    game.submit_action("foo", {"action": "pass"})
    game.submit_action("bar", {"action": "pass"})
    assert game.get_current_player() == "baz"


def test_late_join__immediately__does_not_take_the_turn():
    game = make_game(["foo", None], late_join=LateJoin.IMMEDIATELY)
    claim(game, 1, "bar")
    assert game.get_current_player() == "foo"


@pytest.mark.parametrize(
    "late_join,started,want",
    [
        (LateJoin.NEVER, False, True),
        (LateJoin.NEVER, True, False),
        (LateJoin.NEXT_ROUND, True, True),
        (LateJoin.IMMEDIATELY, True, True),
    ],
)
def test_late_join__seats_are_open(late_join, started, want):
    game = PassThePebbleGame(2, rng=NoSurprises(), late_join=late_join)
    game.players[0].client_id = "foo"
    if started:
        game.start_game()
    assert game.seats_are_open() is want
