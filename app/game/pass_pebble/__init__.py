import logging
import random
from typing import Any

from app.game.base import Game, LateJoin, Player

logger = logging.getLogger()

MIN_PASSES_TO_WIN = 3
MAX_PASSES_TO_WIN = 10
SKIP_CHANCE = 0.25


class PassThePebbleGame(Game):
    """
    This implementation started out courtesy of ChatGPT, and has been embellished
    since by someone enjoying this a little too much.
    This game sounds terribly boring.
    Rules:
    - There's a single "pebble", and on your turn you "pass" it to the next player.
    - Each round randomly picks who starts and how many passes are needed to win.
    - Each pass counts toward that number. The player making the last pass wins
      the round, and their seat keeps the win for later rounds.
    - After a pass, the pebble may skip like a rock on water: there's a 25% chance
      it moves on to another player without counting, and it can keep skipping.
    """

    def __init__(
        self,
        players: int,
        rng: random.Random | None = None,
        late_join: LateJoin = LateJoin.NEXT_ROUND,
    ):
        self.players: dict[int, Player] = {i: Player(i) for i in range(players)}
        self.manager: str | None = None
        self.is_started: bool = False
        self.current_index = 0
        self.round_number = 0
        self.pass_count = 0
        self.passes_to_win = MIN_PASSES_TO_WIN
        self.last_skips = 0
        self.winner_slot: int | None = None
        self.rounds_won: dict[int, int] = dict.fromkeys(self.players, 0)
        self.rng = rng or random.Random()
        self.late_join = late_join
        self.round_slots: set[int] = set()

    def get_public_state(self) -> dict:
        return {
            "current_holder_index": self.current_index,
            "round_number": self.round_number,
            "pass_count": self.pass_count,
            "passes_to_win": self.passes_to_win,
            "last_skips": self.last_skips,
            "rounds_won": self.rounds_won,
            "is_round_over": self.is_round_over(),
        }

    def get_private_state(self, client_id: str) -> dict:
        return {
            "available_actions": self._get_available_actions(client_id),
        }

    def submit_action(self, client_id: str, action: dict) -> None:
        if client_id != self.get_current_player():
            raise ValueError("Not your turn!")

        if action.get("action") not in self._get_available_actions(client_id):
            raise ValueError("Invalid action")

        self._pass()

    def take_default_action(self) -> None:
        if self.get_current_player() is None:
            # Nobody's here to pass or to win, so don't count this as a pass.
            self.last_skips = 0
            self._advance_to_seated_player()
        else:
            self._pass()

    def _pass(self) -> None:
        self.pass_count += 1
        self.last_skips = 0
        if self.pass_count >= self.passes_to_win:
            self.winner_slot = self.current_index
            self.rounds_won[self.current_index] += 1
            return

        self._advance_to_seated_player()
        while self.rng.random() < SKIP_CHANCE:
            self.last_skips += 1
            self._advance_to_seated_player()

    def _advance_to_seated_player(self) -> None:
        for _ in range(len(self.players)):
            self.current_index = (self.current_index + 1) % len(self.players)
            if self.is_seat_in_round(self.current_index):
                logger.info("Next player: %s", self.current_index)
                return
        raise ValueError("No players!")

    def on_seat_claimed(self, slot: int) -> None:
        # Whoever held this seat before, this is someone new to the current round.
        if self.late_join == LateJoin.IMMEDIATELY:
            self.round_slots.add(slot)
        else:
            self.round_slots.discard(slot)

    def is_seat_in_round(self, slot: int) -> bool:
        return slot in self.round_slots and super().is_seat_in_round(slot)

    def get_current_player(self) -> str | None:
        if not self.is_seat_in_round(self.current_index):
            return None
        return self.players[self.current_index].client_id

    def is_round_over(self) -> bool:
        return self.winner_slot is not None

    def get_round_result(self) -> dict:
        if self.winner_slot is None:
            return {}
        return {
            "winner": self.players[self.winner_slot].display_name,
            "slot": self.winner_slot,
        }

    def is_game_over(self) -> bool:
        return False  # Rounds keep coming until everyone goes home.

    def get_final_result(self) -> dict:
        return {}

    def start_game(self) -> dict:
        self.start_next_round()
        logger.info("Game started")
        self.is_started = True
        return self.get_public_state()

    def start_next_round(self) -> None:
        seated = [slot for slot, p in self.players.items() if p.client_id is not None]
        if not seated:
            raise ValueError("Cannot start a round with no players")
        self.round_slots = set(seated)
        self.round_number += 1
        self.pass_count = 0
        self.last_skips = 0
        self.winner_slot = None
        self.passes_to_win = self.rng.randint(MIN_PASSES_TO_WIN, MAX_PASSES_TO_WIN)
        self.current_index = self.rng.choice(seated)
        logger.info(
            "Round %s: player %s starts, %s passes to win",
            self.round_number,
            self.current_index,
            self.passes_to_win,
        )

    def _get_available_actions(self, client_id: str) -> dict[str, Any]:
        actions: dict[str, Any] = {}
        is_my_turn = client_id == self.get_current_player()
        if self.is_started and is_my_turn and not self.is_round_over():
            actions.update({"pass": None})
        return actions
