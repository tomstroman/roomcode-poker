import asyncio
from functools import partial
from unittest.mock import patch

import pytest
from fastapi import status
from httpx import ASGITransport, AsyncClient

from app.api import generate_code, rooms
from app.engine.room import Room
from app.game.base import LateJoin
from app.game.pass_pebble import PassThePebbleGame
from app.main import fastapi_app as app


@pytest.fixture
def async_client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def test_generate_code__avoids_lookalike_characters():
    code = generate_code(2000)
    assert code == code.upper()
    assert not set(code) & set("01OIL")


@pytest.mark.parametrize("length", [1, 2, 3, 4, 5])
def test_generate_code__creates_codes_of_length(length):
    code = generate_code(length)
    assert len(code) == length


async def test_create_game_success(async_client):
    async with async_client as ac:
        response = await ac.post(
            "/create-game/", json={"game_type": "pass_the_pebble", "players": 3}
        )
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert "code" in data
    code = data["code"]
    assert isinstance(code, str)
    assert len(code) > 0
    assert code in rooms


async def test_create_game_invalid_type(async_client):
    async with async_client as ac:
        response = await ac.post(
            "/create-game/", json={"game_type": "duke_nukem_forever", "players": 1}
        )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json().get("detail") == "Unknown game type"


async def test_create_game_code_collision(async_client):
    # first two calls return "DUCK" and third returns "GRAY"
    with patch(
        "app.api.generate_code", side_effect=["DUCK", "DUCK", "GRAY", "DUCK"]
    ) as mocked_gencode:
        async with async_client as ac:
            response1 = await ac.post(
                "/create-game/", json={"game_type": "pass_the_pebble", "players": 2}
            )
            assert response1.status_code == status.HTTP_200_OK
            assert response1.json().get("code") == "DUCK"
            assert set(rooms.keys()) == {"DUCK"}
            assert mocked_gencode.call_count == 1

            response2 = await ac.post(
                "/create-game/", json={"game_type": "pass_the_pebble", "players": 3}
            )
            assert response2.status_code == status.HTTP_200_OK
            assert response2.json().get("code") == "GRAY"
            assert set(rooms.keys()) == {"DUCK", "GRAY"}
            assert mocked_gencode.call_count == 3


async def test_temp_pebble_endpoint(async_client):
    async with async_client as ac:
        response = await ac.get("/play/pass-the-pebble/")
        assert response.status_code == status.HTTP_200_OK
        assert "<html>" in response.content.decode()


@pytest.mark.parametrize("turn_timeout", [1, 601])
async def test_create_game__rejects_out_of_range_turn_timeout(
    async_client, turn_timeout
):
    async with async_client as ac:
        response = await ac.post(
            "/create-game/",
            json={
                "game_type": "pass_the_pebble",
                "players": 2,
                "turn_timeout": turn_timeout,
            },
        )
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


async def test_create_game__applies_turn_timeout(async_client):
    async with async_client as ac:
        response = await ac.post(
            "/create-game/",
            json={"game_type": "pass_the_pebble", "players": 2, "turn_timeout": 10},
        )
    assert rooms[response.json()["code"]].turn_timeout == 10


@pytest.mark.parametrize("late_join", list(LateJoin))
async def test_create_game__applies_late_join(async_client, late_join):
    async with async_client as ac:
        response = await ac.post(
            "/create-game/",
            json={
                "game_type": "pass_the_pebble",
                "players": 2,
                "late_join": late_join.value,
            },
        )
    assert rooms[response.json()["code"]].game.late_join == late_join


async def test_create_game__late_join_defaults_to_next_round(async_client):
    async with async_client as ac:
        response = await ac.post(
            "/create-game/", json={"game_type": "pass_the_pebble", "players": 2}
        )
    assert rooms[response.json()["code"]].game.late_join == LateJoin.NEXT_ROUND


async def test_create_game__rejects_unknown_late_join(async_client):
    async with async_client as ac:
        response = await ac.post(
            "/create-game/",
            json={"game_type": "pass_the_pebble", "players": 2, "late_join": "maybe"},
        )
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


async def test_create_game__rejects_late_join_the_game_does_not_support(async_client):
    with patch.object(
        PassThePebbleGame, "supported_late_join", frozenset({LateJoin.NEVER})
    ):
        async with async_client as ac:
            response = await ac.post(
                "/create-game/",
                json={
                    "game_type": "pass_the_pebble",
                    "players": 2,
                    "late_join": "immediately",
                },
            )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert not rooms


async def test_create_game__unused_room_expires(async_client):
    async with async_client as ac:
        with patch("app.api.Room", partial(Room, empty_room_ttl=0.01)):
            response = await ac.post(
                "/create-game/",
                json={"game_type": "pass_the_pebble", "players": 2},
            )
    assert response.json()["code"] in rooms
    await asyncio.sleep(0.05)
    assert response.json()["code"] not in rooms
