import random
from copy import deepcopy
from typing import Any

import pytest
from fastapi.websockets import WebSocketState

from app.api import rooms
from app.engine.room import Room
from app.game.base import Game, Player


class NoSurprises(random.Random):
    """Takes the randomness out of a game: first choice, 5 passes, no skips."""

    def choice(self, seq):
        return seq[0]

    def randint(self, a, b):
        return 5

    def random(self):
        return 0.99


class ScriptedRolls(NoSurprises):
    """No surprises either, except for skip rolls with the given values."""

    def __init__(self, *rolls):
        super().__init__()
        self.rolls = iter(rolls)

    def random(self):
        return next(self.rolls, 0.99)


class TrivialGame(Game):
    def __init__(self, players: int):
        self.players: dict[int, Player] = {i: Player(i) for i in range(players)}
        self.manager: str | None = None
        self.is_started: bool = False
        self.current_index: int = 0

    def get_public_state(self) -> dict:
        return {}

    def get_private_state(self, client_id: str) -> dict:
        return {}

    def submit_action(self, client_id: str, action: dict) -> None:
        pass

    def take_default_action(self) -> None:
        pass

    def get_current_player(self) -> str | None:
        return self.players[self.current_index].client_id

    def is_round_over(self) -> bool:
        return False

    def get_round_result(self) -> dict:
        return {}

    def start_next_round(self) -> None:
        pass

    def is_game_over(self) -> bool:
        return False

    def get_final_result(self) -> dict:
        return {}

    def start_game(self) -> dict:
        self.is_started = True
        return {}


@pytest.fixture
def trivial_game():
    return TrivialGame(1)


@pytest.fixture
def trivial_room(trivial_game):
    code = "ABC123"
    return Room(code, trivial_game)


@pytest.fixture(autouse=True)
def clear_rooms():
    rooms.clear()


class FakeWebSocket:
    def __init__(self):
        self.sent_messages: list[dict[str, Any]] = []
        self.next_message: dict[str, Any] = {"action": "claim_slot", "slot_id": 0}
        self.application_state = WebSocketState.CONNECTED
        self.client = "fake-client"
        self.close_code: int | None = None

    async def close(self, code: int = 1000):
        self.close_code = code
        self.application_state = WebSocketState.DISCONNECTED

    def stage_next_message(self, message: dict[str, Any]):
        self.next_message = deepcopy(message)

    async def send_json(self, data: dict[str, Any]):
        self.sent_messages.append(data)

    async def receive_json(self) -> dict[str, Any]:
        return self.next_message


@pytest.fixture
def websocket():
    return FakeWebSocket()
