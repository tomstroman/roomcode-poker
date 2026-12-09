import asyncio
import logging
import secrets
import time
import uuid
from collections.abc import Callable, Coroutine
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from fastapi.websockets import WebSocketState

from app.game.base import Game

logger = logging.getLogger()

# Default actions usually settle in a few steps. This only stops a game that never
# reaches a connected player from hanging the server.
MAX_DEFAULT_ACTIONS_PER_SYNC = 1000

# Close codes the client treats as "don't reconnect automatically".
CLOSE_SUPERSEDED = 4001
CLOSE_ROOM_NOT_FOUND = 4004
CLOSE_BAD_HANDSHAKE = 4400


@dataclass
class TurnTimer:
    """Countdown for a disconnected player's turn."""

    client_id: str
    remaining: float
    paused: bool = True
    started_at: float = 0.0
    task: asyncio.Task | None = None

    def time_left(self) -> float:
        if self.paused:
            return self.remaining
        return max(0.0, self.remaining - (time.monotonic() - self.started_at))


class Room(dict[str, WebSocket]):
    """
    Live connections, keyed by client_id, plus the room's reconnection state.

    A client_id identifies a participant rather than a socket: it survives
    reconnects, so seats and the manager role survive them too. A client_id is
    in this dict only while its socket is connected.
    """

    def __init__(
        self,
        code: str,
        game: Game,
        *,
        turn_timeout: float = 45.0,
        disconnect_grace: float = 60.0,
        empty_room_ttl: float = 1800.0,
        on_expired: Callable[[str], Any] | None = None,
    ) -> None:
        super().__init__()
        self.code: str = code
        self.game: Game = game
        self.turn_timeout = turn_timeout
        self.disconnect_grace = disconnect_grace
        self.empty_room_ttl = empty_room_ttl
        self.on_expired = on_expired
        self.away: set[str] = set()
        self._tokens: dict[str, str] = {}
        self._timer: TurnTimer | None = None
        self._grace_tasks: dict[str, asyncio.Task] = {}
        self._expiry_task: asyncio.Task | None = None
        self._background_tasks: set[asyncio.Task] = set()

    # Sending

    async def _send(self, conn: WebSocket, message: dict[str, Any]) -> None:
        """Send without letting one dead socket break a whole broadcast."""
        try:
            await conn.send_json(message)
        except (RuntimeError, OSError, WebSocketDisconnect) as exc:
            logger.info("Could not send to a socket in room %s: %r", self.code, exc)

    async def broadcast(self, message: dict[str, Any]) -> None:
        for conn in list(self.values()):
            await self._send(conn, message)

    async def broadcast_personalized(
        self, common: dict[str, Any], personal: dict[str, Callable[[str], Any]]
    ) -> None:
        for client_id, conn in list(self.items()):
            message = deepcopy(common)
            for key, lookup in personal.items():
                message[key] = lookup(client_id)
            await self._send(conn, message)

    # Room state

    def slot_availability(self) -> dict[int, bool]:
        return {
            slot_id: player.client_id is None
            for slot_id, player in self.game.players.items()
        }

    def slots_by_client(self) -> dict[str, int]:
        return {
            player.client_id: slot_id
            for slot_id, player in self.game.players.items()
            if player.client_id is not None
        }

    def player_names(self) -> dict[int, str | None]:
        return {
            slot_id: (player.display_name if player.client_id is not None else None)
            for slot_id, player in self.game.players.items()
        }

    def seat_status(self) -> dict[int, str | None]:
        def status(client_id: str | None) -> str | None:
            if client_id is None:
                return None
            if client_id in self:
                return "connected"
            return "away" if client_id in self.away else "disconnected"

        return {
            slot_id: status(player.client_id)
            for slot_id, player in self.game.players.items()
        }

    def seats_waiting(self) -> list[int]:
        """Occupied seats that sit out the current round."""
        game = self.game
        if not game.is_started or game.is_round_over():
            return []
        return [
            slot_id
            for slot_id, player in game.players.items()
            if player.client_id is not None and not game.is_seat_in_round(slot_id)
        ]

    def turn_timer_payload(self) -> dict[str, Any] | None:
        if (timer := self._timer) is None:
            return None
        return {
            "slot": self.slots_by_client().get(timer.client_id),
            "remaining_seconds": round(timer.time_left(), 1),
            "duration_seconds": self.turn_timeout,
            "paused": timer.paused,
        }

    def common_payload(self) -> dict[str, Any]:
        return {
            "num_connections": len(self),
            "available_slots": self.slot_availability(),
            "names": self.player_names(),
            "seat_status": self.seat_status(),
            "turn_timer": self.turn_timer_payload(),
            "has_manager": bool(self.game.manager),
            "game_started": self.game.is_started,
            "late_join": self.game.late_join.value,
            "seats_open": self.game.seats_are_open(),
            "seats_waiting": self.seats_waiting(),
        }

    async def broadcast_slots(self) -> None:
        personal = {
            "my_slot": lambda x: self.slots_by_client().get(x),
            "is_manager": lambda x: self.game.manager == x,
        }
        await self.broadcast_personalized(self.common_payload(), personal)

    async def send_game_state(self) -> None:
        game = self.game
        game_state = {
            "public_state": game.get_public_state(),
            "is_over": game.is_game_over(),
            "final_result": (game.get_final_result() if game.is_game_over() else None),
            "round_over": game.is_round_over(),
            "round_result": game.get_round_result(),
        }
        current_player = game.get_current_player()
        for pid, ws in list(self.items()):
            if ws.application_state != WebSocketState.CONNECTED:
                continue
            player_state = {
                "private_state": game.get_private_state(pid),
                "your_turn": current_player == pid,
            }
            await self._send(ws, {**game_state, **player_state})

    async def publish(self) -> None:
        """Bring the turn timer up to date and tell everyone the result."""
        self._sync_turn_timer()
        await self.broadcast_slots()
        if self.game.is_started:
            await self.send_game_state()

    # Connections

    def identify(self, token: Any) -> tuple[str, str, bool]:
        """Return (client_id, token, resumed), issuing a new identity if needed."""
        if isinstance(token, str) and (client_id := self._tokens.get(token)):
            return client_id, token, True
        client_id = str(uuid.uuid4())[:8]
        token = secrets.token_urlsafe(24)
        self._tokens[token] = client_id
        return client_id, token, False

    async def join(self, ws: WebSocket, token: Any) -> str:
        client_id, token, resumed = self.identify(token)
        logger.info(
            "client_id=%s %s room %s at %s",
            client_id,
            "resumed in" if resumed else "joined",
            self.code,
            ws.client,
        )

        previous = self.get(client_id)
        self[client_id] = ws
        self.away.discard(client_id)
        self._cancel_grace(client_id)
        self._cancel_expiry()
        if previous is not None:
            # In the background: closing a half-dead socket can block for a while.
            self._spawn(self._close_superseded(previous))
        self._sync_turn_timer()

        await self._send(
            ws,
            {
                "client_id": client_id,
                "token": token,
                "resumed": resumed,
                **self.common_payload(),
                "my_slot": self.slots_by_client().get(client_id),
                "is_manager": self.game.manager == client_id,
            },
        )
        if not self.game.manager:
            await self.set_manager(client_id, ws)
        await self.publish()
        return client_id

    async def leave(self, client_id: str, ws: WebSocket) -> None:
        """Handle a dropped socket. The participant's seat stays held for them."""
        if self.get(client_id) is not ws:
            return  # Superseded: a newer socket already took over.
        del self[client_id]
        logger.info("client_id=%s disconnected from room %s", client_id, self.code)
        self._grace_tasks[client_id] = self._spawn(self._grace_expired(client_id))
        if not self:
            self.schedule_expiry()
        await self.publish()

    async def _close_superseded(self, ws: WebSocket) -> None:
        try:
            await ws.close(code=CLOSE_SUPERSEDED)
        except (RuntimeError, OSError, WebSocketDisconnect) as exc:
            logger.info("Superseded socket was already closed: %r", exc)

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    def _cancel_grace(self, client_id: str) -> None:
        if (task := self._grace_tasks.pop(client_id, None)) is not None:
            task.cancel()

    async def _grace_expired(self, client_id: str) -> None:
        await asyncio.sleep(self.disconnect_grace)
        self._grace_tasks.pop(client_id, None)
        logger.info("client_id=%s did not return in time", client_id)
        if self.game.manager == client_id:
            await self.release_manager()
        if not self.game.is_started:
            await self.release_slot(client_id)
        await self.publish()

    def schedule_expiry(self) -> None:
        """Delete the room if nobody is connected once empty_room_ttl has passed."""
        self._cancel_expiry()
        self._expiry_task = self._spawn(self._expire_room())

    def _cancel_expiry(self) -> None:
        if self._expiry_task is not None:
            self._expiry_task.cancel()
            self._expiry_task = None

    async def _expire_room(self) -> None:
        await asyncio.sleep(self.empty_room_ttl)
        logger.info("Room %s expired", self.code)
        self._cancel_turn_timer()
        for client_id in list(self._grace_tasks):
            self._cancel_grace(client_id)
        if self.on_expired is not None:
            self.on_expired(self.code)

    async def forget(self, client_id: str) -> None:
        """Handle someone leaving on purpose: nothing is held for them to return to."""
        self._tokens = {t: c for t, c in self._tokens.items() if c != client_id}
        if self.game.manager == client_id:
            await self.release_manager()
        await self.release_slot(client_id)
        await self.publish()

    # Seats and manager

    async def claim_slot(self, slot_id: int, client_id: str) -> None:
        self.game.players[slot_id].set_client_id(client_id)
        self.game.on_seat_claimed(slot_id)
        await self.publish()

    async def release_slot(self, client_id: str) -> bool:
        slots_by_client = self.slots_by_client()
        if (client_slot := slots_by_client.get(client_id)) is None:
            return False

        self.game.players[client_slot].set_client_id(None)
        self.away.discard(client_id)
        self._sync_turn_timer()
        await self.broadcast_slots()
        return True

    async def set_manager(self, client_id: str, conn: WebSocket) -> bool:
        if self.game.manager is None:
            self.game.manager = client_id
            if (client_slot := self.slots_by_client().get(client_id)) is None:
                manager = "A spectator"
            else:
                manager = f"Player {client_slot}"
            await self.broadcast({"info": f"{manager} is the manager now"})
            await self._send(conn, {"info": "You are the manager"})
            return True
        return False

    async def release_manager(self) -> None:
        self.game.manager = None
        # Nobody may be around to resume a pause, so don't leave the game stuck.
        if self._timer is not None and self._timer.paused:
            self._run_turn_timer(self._timer)
        await self.broadcast({"info": "There is no manager"})

    # Turns

    def _any_player_in_round_connected(self) -> bool:
        game = self.game
        return any(
            player.client_id in self and game.is_seat_in_round(slot_id)
            for slot_id, player in game.players.items()
        )

    def _sync_turn_timer(self) -> None:
        """
        Make the turn timer match the game. Call after anything that could change
        whose turn it is or who is connected.
        """
        game = self.game
        for _ in range(MAX_DEFAULT_ACTIONS_PER_SYNC):
            if (
                not game.is_started
                or game.is_game_over()
                or game.is_round_over()
                or not self._any_player_in_round_connected()
            ):
                break  # Nothing to time. With nobody able to act, the game waits.

            current = game.get_current_player()
            if current in self:
                break  # They're here, so it's up to them.

            if current is None or current in self.away:
                self._cancel_turn_timer()
                game.take_default_action()
                continue

            if self._timer is None or self._timer.client_id != current:
                self._cancel_turn_timer()
                self._timer = TurnTimer(current, self.turn_timeout)
                self._run_turn_timer(self._timer)
            return
        else:
            logger.error("Too many default actions in room %s", self.code)

        self._cancel_turn_timer()

    def _run_turn_timer(self, timer: TurnTimer) -> None:
        if timer.task is not None:
            timer.task.cancel()
        timer.paused = False
        timer.started_at = time.monotonic()
        timer.task = self._spawn(self._turn_timer_expired(timer))

    def _cancel_turn_timer(self) -> None:
        if self._timer is not None:
            if self._timer.task is not None:
                self._timer.task.cancel()
            self._timer = None

    async def _turn_timer_expired(self, timer: TurnTimer) -> None:
        await asyncio.sleep(timer.remaining)
        timer.task = None  # So that syncing doesn't cancel this running task.
        logger.info("client_id=%s timed out, now away", timer.client_id)
        try:
            self._mark_away(timer.client_id)
        except Exception as exc:
            logger.exception("Error taking default action: %r", exc)
        await self.publish()

    def _mark_away(self, client_id: str) -> None:
        self.away.add(client_id)
        self._sync_turn_timer()

    async def control_turn_timer(self, client_id: str, command: Any) -> None:
        if self.game.manager != client_id:
            raise ValueError("Only the manager can control the turn timer")
        if (timer := self._timer) is None:
            raise ValueError("No turn timer is running")

        if command == "pause":
            if not timer.paused:
                timer.remaining = timer.time_left()
                timer.paused = True
                if timer.task is not None:
                    timer.task.cancel()
                    timer.task = None
        elif command == "resume":
            if timer.paused:
                self._run_turn_timer(timer)
        elif command == "reset":
            timer.remaining = self.turn_timeout
            self._run_turn_timer(timer)
        elif command == "away":
            self._mark_away(timer.client_id)
        else:
            raise ValueError(f"Unknown timer command: {command}")

        logger.info("Manager applied timer command %s", command)
        await self.publish()

    async def start_next_round(self, client_id: str) -> None:
        game = self.game
        if game.manager != client_id:
            raise ValueError("Only the manager can start the next round")
        if not game.is_started:
            raise ValueError("The game hasn't started yet")
        if game.is_game_over():
            raise ValueError("The game is over")

        game.start_next_round()
        self._cancel_turn_timer()  # Any countdown belonged to the old round.
        await self.publish()

    async def start_game(self, client_id: str, conn: WebSocket) -> bool:
        game = self.game
        if game.manager != client_id:
            await self._send(conn, {"error": "Only the manager can start the game"})
            return False

        if game.is_started:
            await self._send(conn, {"error": "Game already started"})
            return False

        game.start_game()
        await self.broadcast({"info": "Game started"})
        await self.publish()
        return True
