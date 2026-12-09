from abc import ABC, abstractmethod
from dataclasses import dataclass, field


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
        Act for the current seat, whose player is absent or gone. This must move
        the turn along. Poker would check if it's free, and fold otherwise.
        """
        pass  # pragma: no cover

    @abstractmethod
    def get_current_player(self) -> str | None:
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
