import logging
import os
import random

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.websockets import WebSocketState
from pydantic import BaseModel, Field

from app.engine.action_handlers import handle_ws_message
from app.engine.room import CLOSE_BAD_HANDSHAKE, CLOSE_ROOM_NOT_FOUND, Room
from app.game.base import LateJoin
from app.game.pass_pebble import PassThePebbleGame

router = APIRouter()

logger = logging.getLogger()


rooms: dict[str, Room] = {}

# Codes get read aloud and typed on phones, so leave out look-alikes: 0/O, 1/I/L.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generate_code(length: int = 4) -> str:
    return "".join(random.choices(CODE_ALPHABET, k=length))


class CreateGameRequest(BaseModel):
    game_type: str
    players: int
    turn_timeout: float = Field(default=45.0, ge=5, le=600)
    late_join: LateJoin = LateJoin.NEXT_ROUND


@router.post("/create-game/")
async def create_game(request: CreateGameRequest) -> dict:
    if request.game_type == "pass_the_pebble":
        game_class = PassThePebbleGame
    else:
        raise HTTPException(status_code=400, detail="Unknown game type")

    if request.late_join not in game_class.supported_late_join:
        raise HTTPException(
            status_code=400, detail="This game doesn't support that late join rule"
        )
    game = game_class(request.players, late_join=request.late_join)

    code = generate_code()
    while code in rooms:
        code = generate_code()
    room = Room(
        code,
        game,
        turn_timeout=request.turn_timeout,
        on_expired=lambda expired: rooms.pop(expired, None),
    )
    rooms[code] = room
    room.schedule_expiry()  # In case nobody ever joins.
    return {"code": code}


# Basic UI page
@router.get("/play/pass-the-pebble/", response_class=HTMLResponse)
async def play_pass_the_pebble(request: Request) -> FileResponse:
    file_path = os.path.join("app", "static", "pass_the_pebble.html")
    return FileResponse(file_path)


@router.websocket("/ws/{code}/")
async def game_ws(websocket: WebSocket, code: str) -> None:
    await websocket.accept()
    if (room := rooms.get(code.upper())) is None:
        await websocket.send_json({"error": "Game room not found"})
        await websocket.close(code=CLOSE_ROOM_NOT_FOUND)
        return

    # The first message says who this is. A token in the URL would end up in logs.
    try:
        hello = await websocket.receive_json()
    except WebSocketDisconnect:
        return
    except ValueError:
        hello = None
    if not isinstance(hello, dict) or hello.get("action") != "hello":
        await websocket.send_json({"error": "Expected a hello message first"})
        await websocket.close(code=CLOSE_BAD_HANDSHAKE)
        return

    client_id = await room.join(websocket, hello.get("token"))

    try:
        while True:
            try:
                data = await websocket.receive_json()
                context = {
                    "ws": websocket,
                    "room": room,
                    "client_id": client_id,
                    "data": data,
                }
                await handle_ws_message(context)

            except WebSocketDisconnect:
                raise
            except Exception as exc:
                # The socket can already be closed, such as when superseded.
                if (
                    websocket.application_state != WebSocketState.CONNECTED
                    or "got 'websocket.close'" in str(exc)
                ):
                    raise WebSocketDisconnect from exc

                logger.exception("Error handling WebSocket message: %r", exc)
                await websocket.send_json(
                    {"error": "Server error while handling your action"}
                )

    except WebSocketDisconnect:
        await room.leave(client_id, websocket)
