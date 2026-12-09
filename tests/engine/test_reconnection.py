import asyncio

import pytest

from app.engine.action_handlers import claim_slot
from app.engine.room import CLOSE_SUPERSEDED, Room
from app.game.base import LateJoin
from app.game.pass_pebble import PassThePebbleGame
from tests.conftest import FakeWebSocket, NoSurprises, ScriptedRolls

TIMEOUT = 0.05
LONG_ENOUGH = TIMEOUT * 3


@pytest.fixture
def room():
    return Room(
        "ROOM",
        PassThePebbleGame(2, rng=NoSurprises()),
        turn_timeout=TIMEOUT,
        disconnect_grace=TIMEOUT,
        empty_room_ttl=TIMEOUT,
    )


async def seat(room, slot):
    """Join a new participant and seat them. Returns (client_id, token, ws)."""
    ws = FakeWebSocket()
    client_id = await room.join(ws, None)
    await room.claim_slot(slot, client_id)
    token = next(t for t, c in room._tokens.items() if c == client_id)
    return client_id, token, ws


@pytest.fixture
async def started(room):
    """A started game with two seated players. It's alice's turn."""
    alice = await seat(room, 0)
    bob = await seat(room, 1)
    await room.start_game(alice[0], alice[2])
    return alice, bob


def last(ws, key):
    return next(m for m in reversed(ws.sent_messages) if key in m)


async def test_join__new_client_gets_identity(room):
    ws = FakeWebSocket()
    client_id = await room.join(ws, None)
    welcome = ws.sent_messages[0]
    assert welcome["client_id"] == client_id
    assert welcome["resumed"] is False
    assert welcome["token"]


@pytest.mark.parametrize("token", ["unknown", 123, None])
async def test_join__unusable_token_gets_new_identity(room, token):
    first = await room.join(FakeWebSocket(), None)
    ws = FakeWebSocket()
    assert await room.join(ws, token) != first
    assert ws.sent_messages[0]["resumed"] is False


async def test_token_is_only_sent_to_its_owner(room):
    alice_ws = FakeWebSocket()
    await room.join(alice_ws, None)
    bob_ws = FakeWebSocket()
    await room.join(bob_ws, None)
    alice_token = alice_ws.sent_messages[0]["token"]
    assert not any(m.get("token") == alice_token for m in bob_ws.sent_messages)
    assert not any("token" in m for m in alice_ws.sent_messages[1:])


async def test_resume__restores_seat_and_manager_and_sends_state(room, started):
    (alice_id, alice_token, alice_ws), _ = started
    await room.leave(alice_id, alice_ws)

    ws = FakeWebSocket()
    assert await room.join(ws, alice_token) == alice_id

    welcome = ws.sent_messages[0]
    assert welcome["resumed"] is True
    assert welcome["my_slot"] == 0
    assert welcome["is_manager"] is True
    assert last(ws, "private_state")["your_turn"] is True


async def test_resume__welcome_has_no_stale_timer(room, started):
    (alice_id, alice_token, alice_ws), _ = started
    await room.leave(alice_id, alice_ws)
    assert room.turn_timer_payload() is not None

    ws = FakeWebSocket()
    await room.join(ws, alice_token)

    assert ws.sent_messages[0]["turn_timer"] is None


async def test_supersede__closes_old_socket_and_ignores_its_disconnect(room):
    client_id, token, old = await seat(room, 0)
    new = FakeWebSocket()
    await room.join(new, token)
    await asyncio.sleep(0)

    assert old.close_code == CLOSE_SUPERSEDED
    assert room[client_id] is new

    await room.leave(client_id, old)
    assert room[client_id] is new
    assert room.seat_status()[0] == "connected"


async def test_lobby__seat_held_during_grace_then_released(room):
    alice_id, _, alice_ws = await seat(room, 0)
    await room.join(FakeWebSocket(), None)

    await room.leave(alice_id, alice_ws)
    assert room.game.players[0].client_id == alice_id
    assert room.seat_status()[0] == "disconnected"

    await asyncio.sleep(LONG_ENOUGH)
    assert room.game.players[0].client_id is None


async def test_lobby__return_within_grace_keeps_seat_and_manager(room):
    alice_id, token, alice_ws = await seat(room, 0)
    await room.join(FakeWebSocket(), None)
    await room.leave(alice_id, alice_ws)

    await room.join(FakeWebSocket(), token)
    await asyncio.sleep(LONG_ENOUGH)

    assert room.game.players[0].client_id == alice_id
    assert room.game.manager == alice_id


async def test_started__seat_held_past_grace_but_manager_released(room, started):
    _, (bob_id, _, bob_ws) = started
    alice_id = room.game.manager
    await room.leave(bob_id, bob_ws)
    await room.leave(alice_id, room[alice_id])
    await asyncio.sleep(LONG_ENOUGH)

    assert room.game.players[0].client_id == alice_id
    assert room.game.players[1].client_id == bob_id
    assert room.game.manager is None


async def test_timer__not_started_when_current_player_connected(room, started):
    _, (bob_id, _, bob_ws) = started
    await room.leave(bob_id, bob_ws)
    assert room.turn_timer_payload() is None


async def test_timer__expiry_takes_default_action_and_marks_away(room, started):
    (alice_id, _, alice_ws), (_, _, bob_ws) = started
    await room.leave(alice_id, alice_ws)

    timer = room.turn_timer_payload()
    assert timer["slot"] == 0
    assert timer["paused"] is False
    assert room.game.pass_count == 0

    await asyncio.sleep(LONG_ENOUGH)

    assert room.game.pass_count == 1
    assert room.game.current_index == 1
    assert room.seat_status()[0] == "away"
    assert room.turn_timer_payload() is None
    assert last(bob_ws, "private_state")["your_turn"] is True


async def test_timer__away_player_acts_immediately_on_later_turns(room, started):
    (alice_id, _, alice_ws), (bob_id, _, _) = started
    await room.leave(alice_id, alice_ws)
    await asyncio.sleep(LONG_ENOUGH)
    assert room.game.pass_count == 1

    room.game.submit_action(bob_id, {"action": "pass"})
    await room.publish()

    assert room.game.pass_count == 3
    assert room.game.current_index == 1
    assert room.turn_timer_payload() is None


async def test_timer__return_clears_away_and_timer(room, started):
    (alice_id, token, alice_ws), _ = started
    await room.leave(alice_id, alice_ws)
    await asyncio.sleep(LONG_ENOUGH)
    assert room.seat_status()[0] == "away"

    await room.join(FakeWebSocket(), token)
    assert room.seat_status()[0] == "connected"

    await room.leave(alice_id, room[alice_id])
    assert room.seat_status()[0] == "disconnected"


async def test_timer__return_during_countdown_cancels_it(room, started):
    (alice_id, token, alice_ws), _ = started
    await room.leave(alice_id, alice_ws)
    await room.join(FakeWebSocket(), token)

    assert room.turn_timer_payload() is None
    await asyncio.sleep(LONG_ENOUGH)
    assert room.game.pass_count == 0


async def test_timer__game_pauses_when_no_seated_player_is_connected(room, started):
    (alice_id, alice_token, alice_ws), (bob_id, _, bob_ws) = started
    await room.join(FakeWebSocket(), None)  # A spectator stays connected.
    await room.leave(bob_id, bob_ws)
    await room.leave(alice_id, alice_ws)

    assert room.turn_timer_payload() is None
    await asyncio.sleep(LONG_ENOUGH)
    assert room.game.pass_count == 0

    await room.join(FakeWebSocket(), alice_token)
    assert room.game.pass_count == 0
    assert room.game.current_index == 0


async def test_release__turn_moves_past_vacated_seat(room, started):
    (alice_id, _, _), _ = started
    await room.release_slot(alice_id)
    assert room.game.pass_count == 0
    assert room.game.current_index == 1


async def test_release__last_seated_player_does_not_raise(room):
    alice_id, _, alice_ws = await seat(room, 0)
    await room.start_game(alice_id, alice_ws)
    await room.release_slot(alice_id)
    assert room.game.pass_count == 0


async def test_control__pause_stops_countdown_until_resumed(room, started):
    (alice_id, _, alice_ws), (bob_id, _, bob_ws) = started
    await room.leave(bob_id, bob_ws)
    room.game.submit_action(alice_id, {"action": "pass"})
    await room.publish()
    assert room.turn_timer_payload()["slot"] == 1

    await room.control_turn_timer(alice_id, "pause")
    assert last(alice_ws, "turn_timer")["turn_timer"]["paused"] is True
    await asyncio.sleep(LONG_ENOUGH)
    assert room.game.pass_count == 1

    remaining = room.turn_timer_payload()["remaining_seconds"]
    assert 0 <= remaining <= TIMEOUT
    await room.control_turn_timer(alice_id, "pause")  # Harmless when repeated.

    await room.control_turn_timer(alice_id, "resume")
    assert room.turn_timer_payload()["paused"] is False
    await room.control_turn_timer(alice_id, "resume")  # Harmless when repeated.
    await asyncio.sleep(LONG_ENOUGH)
    assert room.game.pass_count == 2


async def test_control__reset_restores_full_time_and_runs(room, started):
    (alice_id, _, _), (bob_id, _, bob_ws) = started
    room.turn_timeout = 30.0
    await room.leave(bob_id, bob_ws)
    room.game.submit_action(alice_id, {"action": "pass"})
    await room.publish()
    await room.control_turn_timer(alice_id, "pause")
    room._timer.remaining = 1.0

    await room.control_turn_timer(alice_id, "reset")

    timer = room.turn_timer_payload()
    assert timer["paused"] is False
    assert timer["remaining_seconds"] == pytest.approx(30.0, abs=0.5)


async def test_control__away_acts_immediately(room, started):
    (alice_id, _, _), (bob_id, _, bob_ws) = started
    await room.leave(bob_id, bob_ws)
    room.game.submit_action(alice_id, {"action": "pass"})
    await room.publish()
    await room.control_turn_timer(alice_id, "pause")

    await room.control_turn_timer(alice_id, "away")

    assert room.game.pass_count == 2
    assert room.seat_status()[1] == "away"
    assert room.turn_timer_payload() is None


async def test_control__return_clears_a_paused_timer(room, started):
    (alice_id, _, _), (bob_id, bob_token, bob_ws) = started
    await room.leave(bob_id, bob_ws)
    room.game.submit_action(alice_id, {"action": "pass"})
    await room.publish()
    await room.control_turn_timer(alice_id, "pause")

    await room.join(FakeWebSocket(), bob_token)

    assert room.turn_timer_payload() is None
    assert room.game.pass_count == 1


async def test_control__pause_applies_only_to_that_turn(room):
    room.game = PassThePebbleGame(3, rng=NoSurprises())
    alice_id, _, alice_ws = await seat(room, 0)
    bob_id, _, bob_ws = await seat(room, 1)
    carol_id, _, carol_ws = await seat(room, 2)
    await room.start_game(alice_id, alice_ws)
    await room.leave(bob_id, bob_ws)
    await room.leave(carol_id, carol_ws)
    room.game.submit_action(alice_id, {"action": "pass"})
    await room.publish()
    await room.control_turn_timer(alice_id, "pause")

    await room.control_turn_timer(alice_id, "away")

    timer = room.turn_timer_payload()
    assert timer["slot"] == 2
    assert timer["paused"] is False


async def test_control__requires_manager(room, started):
    (alice_id, _, alice_ws), (bob_id, _, _) = started
    await room.leave(alice_id, alice_ws)
    with pytest.raises(ValueError, match="Only the manager"):
        await room.control_turn_timer(bob_id, "pause")


async def test_control__requires_running_timer(room, started):
    (alice_id, _, _), _ = started
    with pytest.raises(ValueError, match="No turn timer"):
        await room.control_turn_timer(alice_id, "pause")


async def test_control__rejects_unknown_command(room, started):
    (alice_id, _, _), (bob_id, _, bob_ws) = started
    await room.leave(bob_id, bob_ws)
    room.game.submit_action(alice_id, {"action": "pass"})
    await room.publish()
    with pytest.raises(ValueError, match="Unknown timer command"):
        await room.control_turn_timer(alice_id, "explode")


async def test_manager_loss_resumes_a_paused_timer(room, started):
    (alice_id, _, _), (bob_id, _, bob_ws) = started
    await room.leave(bob_id, bob_ws)
    room.game.submit_action(alice_id, {"action": "pass"})
    await room.publish()
    await room.control_turn_timer(alice_id, "pause")

    await room.release_manager()

    assert room.turn_timer_payload()["paused"] is False


async def test_empty_room__expires(room):
    expired: list[str] = []
    room.on_expired = expired.append
    client_id, _, ws = await seat(room, 0)
    await room.leave(client_id, ws)
    await asyncio.sleep(LONG_ENOUGH)
    assert expired == ["ROOM"]


async def test_empty_room__rejoining_cancels_expiry(room):
    expired: list[str] = []
    room.on_expired = expired.append
    client_id, token, ws = await seat(room, 0)
    await room.leave(client_id, ws)
    await room.join(FakeWebSocket(), token)
    await asyncio.sleep(LONG_ENOUGH)
    assert expired == []


async def test_broadcast_survives_a_dead_socket(room):
    class DeadWebSocket(FakeWebSocket):
        async def send_json(self, data):
            raise RuntimeError("socket is closed")

    live = FakeWebSocket()
    room["dead"] = DeadWebSocket()
    room["live"] = live
    await room.broadcast({"info": "hello"})
    assert live.sent_messages == [{"info": "hello"}]


async def win_round(room):
    """Pass until the round ends, with both players present."""
    while not room.game.is_round_over():
        current = room.game.get_current_player()
        room.game.submit_action(current, {"action": "pass"})
    await room.publish()


async def test_next_round__keeps_scores_and_seats(room, started):
    (alice_id, _, alice_ws), (bob_id, _, _) = started
    await win_round(room)
    assert room.game.rounds_won == {0: 1, 1: 0}

    await room.start_next_round(alice_id)

    assert room.game.round_number == 2
    assert room.game.pass_count == 0
    assert room.game.rounds_won == {0: 1, 1: 0}
    assert room.game.players[1].client_id == bob_id
    state = last(alice_ws, "private_state")
    assert state["round_over"] is False
    assert state["public_state"]["rounds_won"] == {0: 1, 1: 0}


async def test_next_round__mid_round_abandons_without_scoring(room, started):
    (alice_id, _, _), (_bob_id, _, _) = started
    room.game.submit_action(alice_id, {"action": "pass"})

    await room.start_next_round(alice_id)

    assert room.game.round_number == 2
    assert room.game.pass_count == 0
    assert room.game.rounds_won == {0: 0, 1: 0}


async def test_next_round__restarts_countdown_for_same_absent_player(room, started):
    (alice_id, _, alice_ws), (bob_id, _, _) = started
    room.turn_timeout = 30.0
    room.game.submit_action(alice_id, {"action": "pass"})
    room.game.submit_action(bob_id, {"action": "pass"})
    await room.leave(alice_id, alice_ws)
    room.game.manager = bob_id
    await room.control_turn_timer(bob_id, "pause")
    room._timer.remaining = 1.0

    await room.start_next_round(bob_id)

    timer = room.turn_timer_payload()
    assert timer["paused"] is False
    assert timer["remaining_seconds"] == pytest.approx(30.0, abs=0.5)


async def test_next_round__away_player_stays_away(room, started):
    (alice_id, _, _), (bob_id, _, bob_ws) = started
    await room.leave(bob_id, bob_ws)
    room.game.submit_action(alice_id, {"action": "pass"})
    await room.publish()
    await room.control_turn_timer(alice_id, "away")

    await room.start_next_round(alice_id)

    assert room.seat_status()[1] == "away"


@pytest.mark.parametrize(
    "who,match",
    [("bob", "Only the manager"), ("alice", None)],
)
async def test_next_round__permissions(room, started, who, match):
    (alice_id, _, _), (bob_id, _, _) = started
    client_id = alice_id if who == "alice" else bob_id
    if match:
        with pytest.raises(ValueError, match=match):
            await room.start_next_round(client_id)
    else:
        await room.start_next_round(client_id)


async def test_next_round__requires_started_game(room):
    alice_id, _, _ = await seat(room, 0)
    with pytest.raises(ValueError, match="hasn't started"):
        await room.start_next_round(alice_id)


async def test_next_round__refused_once_game_is_over(room, started):
    (alice_id, _, _), _ = started
    room.game.is_game_over = lambda: True
    with pytest.raises(ValueError, match="The game is over"):
        await room.start_next_round(alice_id)


async def test_timer__not_started_after_round_ends(room, started):
    (_alice_id, _, _), (bob_id, _, bob_ws) = started
    await win_round(room)
    await room.leave(bob_id, bob_ws)
    assert room.turn_timer_payload() is None


async def test_timer__skip_chain_longer_than_table_still_settles(room, started):
    """Skips can land on an away player many times in a row without stalling."""
    (alice_id, _, _), (bob_id, _, bob_ws) = started
    await room.leave(bob_id, bob_ws)
    room.away.add(bob_id)
    # Alice passes to bob. Then each of bob's passes skips back around to bob.
    room.game.rng = ScriptedRolls(0.99, 0.1, 0.99, 0.1, 0.99, 0.1, 0.99)

    room.game.submit_action(alice_id, {"action": "pass"})
    await room.publish()

    assert room.game.pass_count == 5
    assert room.game.get_round_result()["slot"] == 1


async def test_late_join__next_round__newcomer_waits(room, started):
    (alice_id, _, _), _ = started
    room.game = PassThePebbleGame(3, rng=NoSurprises())
    room.game.players[0].client_id = alice_id
    room.game.players[1].client_id = "bob"
    room.game.manager = alice_id
    room.game.start_game()

    ws = FakeWebSocket()
    carol_id = await room.join(ws, None)
    await room.claim_slot(2, carol_id)

    assert last(ws, "my_slot")["my_slot"] == 2
    assert last(ws, "seats_waiting")["seats_waiting"] == [2]
    assert last(ws, "private_state")["private_state"] == {"available_actions": {}}

    await room.start_next_round(alice_id)
    assert last(ws, "seats_waiting")["seats_waiting"] == []


async def test_late_join__nobody_waits_between_rounds(room, started):
    (alice_id, _, _), (bob_id, _, _) = started
    await win_round(room)
    await room.release_slot(bob_id)
    carol_id = await room.join(FakeWebSocket(), None)
    await room.claim_slot(1, carol_id)
    assert room.seats_waiting() == []
    assert not room.game.is_seat_in_round(1)

    await room.start_next_round(alice_id)
    assert room.game.is_seat_in_round(1)


async def test_late_join__immediately__nobody_waits(room):
    room.game = PassThePebbleGame(3, rng=NoSurprises(), late_join=LateJoin.IMMEDIATELY)
    alice_id, _, alice_ws = await seat(room, 0)
    await seat(room, 1)
    await room.start_game(alice_id, alice_ws)
    await seat(room, 2)
    assert room.seats_waiting() == []


async def test_late_join__never__refuses_newcomer_but_not_returning_player(
    room, websocket
):
    room.game = PassThePebbleGame(2, rng=NoSurprises(), late_join=LateJoin.NEVER)
    alice_id, alice_token, alice_ws = await seat(room, 0)
    await room.start_game(alice_id, alice_ws)

    context = {
        "ws": websocket,
        "client_id": "newcomer",
        "room": room,
        "data": {"action": "claim_slot", "slot": 1},
    }
    await claim_slot(context)
    assert websocket.sent_messages == [{"error": "Seats are closed for this game"}]
    assert room.game.players[1].client_id is None
    assert room.common_payload()["seats_open"] is False

    await room.leave(alice_id, alice_ws)
    ws = FakeWebSocket()
    assert await room.join(ws, alice_token) == alice_id
    assert ws.sent_messages[0]["my_slot"] == 0


async def test_late_join__never__giving_up_a_seat_is_final(room, websocket):
    room.game = PassThePebbleGame(2, rng=NoSurprises(), late_join=LateJoin.NEVER)
    alice_id, _, alice_ws = await seat(room, 0)
    await room.start_game(alice_id, alice_ws)
    await room.release_slot(alice_id)

    context = {
        "ws": websocket,
        "client_id": alice_id,
        "room": room,
        "data": {"action": "claim_slot", "slot": 0},
    }
    await claim_slot(context)
    assert websocket.sent_messages == [{"error": "Seats are closed for this game"}]


async def test_late_join__only_waiting_player_connected_pauses_game(room):
    room.game = PassThePebbleGame(3, rng=NoSurprises())
    alice_id, alice_token, alice_ws = await seat(room, 0)
    bob_id, _, bob_ws = await seat(room, 1)
    await room.start_game(alice_id, alice_ws)
    await seat(room, 2)

    await room.leave(bob_id, bob_ws)
    await room.leave(alice_id, alice_ws)

    assert room.turn_timer_payload() is None
    await asyncio.sleep(LONG_ENOUGH)
    assert room.game.pass_count == 0

    await room.join(FakeWebSocket(), alice_token)
    assert room.game.get_current_player() == alice_id


async def test_late_join__round_with_nobody_left_can_be_restarted(room):
    room.game = PassThePebbleGame(2, rng=NoSurprises())
    alice_id, _, alice_ws = await seat(room, 0)
    await room.start_game(alice_id, alice_ws)
    carol_id, _, _ = await seat(room, 1)

    await room.release_slot(alice_id)  # Nobody in the round is left to pass to.
    assert room.game.pass_count == 0

    await room.start_next_round(alice_id)
    assert room.game.get_current_player() == carol_id


async def test_late_join__newcomer_cannot_act_in_a_paused_round(room):
    """With nobody in the round connected, a vacated current seat sits still."""
    alice_id, _, alice_ws = await seat(room, 0)
    bob_id, _, bob_ws = await seat(room, 1)
    await room.start_game(alice_id, alice_ws)
    await room.leave(bob_id, bob_ws)
    await room.release_slot(alice_id)
    assert room.game.current_index == 0

    ws = FakeWebSocket()
    carol_id = await room.join(ws, None)
    await room.claim_slot(0, carol_id)

    assert room.game.get_current_player() is None
    assert last(ws, "private_state")["private_state"] == {"available_actions": {}}
    assert last(ws, "seats_waiting")["seats_waiting"] == [0]


async def test_forget__frees_seat_and_manager_and_token(room, started):
    (alice_id, alice_token, _), (_, _, bob_ws) = started

    await room.forget(alice_id)

    assert room.game.players[0].client_id is None
    assert room.game.manager is None
    assert room.game.current_index == 1
    assert last(bob_ws, "has_manager")["has_manager"] is False
    new_id, _, resumed = room.identify(alice_token)
    assert new_id != alice_id
    assert resumed is False


async def test_forget__game_continues_for_others(room, started):
    (_, _, _), (bob_id, _, bob_ws) = started
    await room.forget(bob_id)
    assert room.game.players[1].client_id is None
    assert last(bob_ws, "private_state")
    assert room.game.players[0].client_id is not None
