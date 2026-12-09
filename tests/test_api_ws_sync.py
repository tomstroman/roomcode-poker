import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import rooms
from app.engine.room import CLOSE_BAD_HANDSHAKE, CLOSE_ROOM_NOT_FOUND, CLOSE_SUPERSEDED
from app.main import fastapi_app as app

client = TestClient(app)
HELLO = {"action": "hello", "token": None}


def test_ws_room_not_found():
    assert "FOO" not in rooms
    with client.websocket_connect("/ws/FOO/") as ws:
        message = ws.receive_json()
        assert message.get("error") == "Game room not found"
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == CLOSE_ROOM_NOT_FOUND


@pytest.mark.parametrize("send", ["send_text", "send_json"])
def test_ws_requires_hello_first(trivial_room, send):
    rooms[trivial_room.code] = trivial_room
    with client.websocket_connect(f"/ws/{trivial_room.code}/") as ws:
        if send == "send_text":
            ws.send_text("not json")
        else:
            ws.send_json({"action": "start_game"})
        assert ws.receive_json()["error"] == "Expected a hello message first"
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == CLOSE_BAD_HANDSHAKE
    assert not trivial_room


def test_ws_room_code_ignores_case(trivial_room):
    rooms[trivial_room.code] = trivial_room
    with client.websocket_connect(f"/ws/{trivial_room.code.lower()}/") as ws:
        ws.send_json(HELLO)
        assert "client_id" in ws.receive_json()
    assert trivial_room.code.lower() != trivial_room.code


def test_ws_resume_keeps_identity_and_seat(trivial_room):
    room = trivial_room
    rooms[room.code] = room
    with client.websocket_connect(f"/ws/{room.code}/") as ws:
        ws.send_json(HELLO)
        welcome = ws.receive_json()
        ws.send_json({"action": "claim_slot", "slot": 0})
        while ws.receive_json().get("my_slot") != 0:
            pass
    assert not room
    assert room.game.players[0].client_id == welcome["client_id"]

    with client.websocket_connect(f"/ws/{room.code}/") as ws:
        ws.send_json({"action": "hello", "token": welcome["token"]})
        resumed = ws.receive_json()

    assert resumed["resumed"] is True
    assert resumed["client_id"] == welcome["client_id"]
    assert resumed["my_slot"] == 0
    assert resumed["is_manager"] is True


def test_ws_newer_connection_supersedes_older(trivial_room):
    room = trivial_room
    rooms[room.code] = room
    with client.websocket_connect(f"/ws/{room.code}/") as first:
        first.send_json(HELLO)
        token = first.receive_json()["token"]
        with client.websocket_connect(f"/ws/{room.code}/") as second:
            second.send_json({"action": "hello", "token": token})
            second.receive_json()
            with pytest.raises(WebSocketDisconnect) as exc:
                while True:
                    first.receive_json()
            assert exc.value.code == CLOSE_SUPERSEDED
            assert len(room) == 1


def test_ws_first_client_connect(trivial_room):
    room = trivial_room
    assert room.code not in rooms
    rooms[room.code] = room
    assert not room.items()
    with client.websocket_connect(f"/ws/{room.code}/") as ws:
        ws.send_json(HELLO)
        message = ws.receive_json()
        client_id = next(iter(room.keys()))
        assert message["client_id"] == client_id

        message = ws.receive_json()
        assert len(room.items()) == 1
        # These details come from room.set_manager behavior - change?
        assert message.get("info") == "A spectator is the manager now"
        message = ws.receive_json()
        assert message.get("info") == "You are the manager"
        message = ws.receive_json()
        # From room.broadcast_slots()
        assert message["my_slot"] is None
        assert message["available_slots"] == {"0": True}


def test_ws_second_client_connect(trivial_room):
    room = trivial_room
    assert room.code not in rooms
    rooms[room.code] = room
    assert not room.items()
    with client.websocket_connect(f"/ws/{room.code}/") as ws_1:
        ws_1.send_json(HELLO)
        _ = ws_1.receive_json()
        assert len(room.items()) == 1
        client_id_1 = next(iter(room.keys()))
        with client.websocket_connect(f"/ws/{room.code}/") as ws_2:
            ws_2.send_json(HELLO)
            message = ws_2.receive_json()
            client_ids = list(room.keys())
            assert len(client_ids) == 2
            client_ids.remove(client_id_1)
            client_id_2 = client_ids[0]
            assert message["client_id"] == client_id_2
            message = ws_2.receive_json()
            assert message.get("available_slots") == {"0": True}
