from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import ClassVar


class LateJoin(StrEnum):
    """What happens when someone claims a seat after the game has started."""

    IMMEDIATELY = "immediately"  # They enter the current round's turn order.
    NEXT_ROUND = "next_round"  # They hold the seat, and play from the next round.
    NEVER = "never"  # Seats are closed, so they stay a spectator.


class Player:
    def __init__(self, slot_index: int):
        self.slot_index: int = slot_index
        self.display_name: str = f"Player {slot_index}"
        self.client_id: str | None = None

    def set_display_name(self, display_name: str) -> None:
        self.display_name = display_name

    def set_client_id(self, client_id: str | None) -> None:
        self.client_id = client_id


@dataclass
class Game(ABC):
    players: dict[int, Player] = field(default_factory=dict)
    manager: str | None = field(default_factory=str)
    is_started: bool = field(default_factory=bool)
    current_index: int = field(default_factory=int)
    late_join: LateJoin = LateJoin.NEXT_ROUND

    supported_late_join: ClassVar[frozenset[LateJoin]] = frozenset(LateJoin)

    def seats_are_open(self) -> bool:
        return not self.is_started or self.late_join != LateJoin.NEVER

    def on_seat_claimed(self, slot: int) -> None:  # noqa: B027
        """Called after a seat is claimed. Most useful for tracking who's in a round."""

    def is_seat_in_round(self, slot: int) -> bool:
        """Whether the current round includes this seat, if someone holds it."""
        return self.players[slot].client_id is not None

    @abstractmethod
    def get_public_state(self) -> dict:
        pass  # pragma: no cover

    @abstractmethod
    def get_private_state(self, client_id: str) -> dict:
        pass  # pragma: no cover

    @abstractmethod
    def submit_action(self, client_id: str, action: dict) -> None:
        pass  # pragma: no cover

    @abstractmethod
    def take_default_action(self) -> None:
        """
        Act for the current seat, whose player is absent or gone. Repeated calls
        must eventually reach another player or end the round. Poker would check if
        it's free, and fold otherwise.
        """
        pass  # pragma: no cover

    @abstractmethod
    def get_current_player(self) -> str | None:
        pass  # pragma: no cover

    @abstractmethod
    def is_round_over(self) -> bool:
        pass  # pragma: no cover

    @abstractmethod
    def get_round_result(self) -> dict:
        pass  # pragma: no cover

    @abstractmethod
    def start_next_round(self) -> None:
        """
        Begin the next round with the current seats. What carries over is up to
        the game: scores here, stacks in poker. This may be called mid-round, which
        abandons that round. It raises ValueError if a round can't start.
        """
        pass  # pragma: no cover

    @abstractmethod
    def is_game_over(self) -> bool:
        pass  # pragma: no cover

    @abstractmethod
    def get_final_result(self) -> dict:
        pass  # pragma: no cover

    @abstractmethod
    def start_game(self) -> dict:
        pass  # pragma: no cover
