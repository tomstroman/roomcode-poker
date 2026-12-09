# roomcode-poker
Play poker in person with digital cards and chips!

A lightweight backend server for running browser-based multiplayer poker games with real-time updates and simple setup via room codes.

(Is this README unusually rich in emoji content? Yes, it is. That's because this is
*also* an attempt to get a feel for ChatGPT as a programming companion.)

## 🎯 Project Goals

`roomcode-poker` aims to replicate the feel of in-person poker games with digital cards and chips:
- No account system or long-term persistence
- Easy game creation via room codes (similar to Jackbox-style games)
- Smooth reconnection and in-room player verification
- Fast and lightweight enough to run on a small cloud VM

## 🚧 Current Status

The room server works, but **poker itself isn't implemented yet**. The only playable game is Pass the Pebble, a placeholder used to exercise the platform.

Working today:
- 💬 Room creation by code, with real-time updates via WebSockets
- 👥 Player slots, spectators, display names, and a room manager who starts the game
- 🔒 Public state for everyone, plus private state per client
- 🔄 Automatic reconnection: seats and the manager role survive dropped connections, phone locks and page reloads
- ⏱️ A countdown when a disconnected player's turn comes up, which the manager can pause, restart or skip
- 🔁 Rounds: the manager starts the next round with the same seats, and scores carry over
- 🚪 Leaving a room on purpose, which frees your seat and any manager role
- 🪑 A per-game rule for late arrivals: play immediately, play from the next round, or stay a spectator
- 🪨 Pass the Pebble with randomized rounds, and a pebble that sometimes skips
- 🧩 A `Game` interface (`app/game/base.py`) for strictly turn-based games

Not built yet:
- 🃏 Poker: cards, betting, hand evaluation
- ✅ Claiming a seat from a new device or a cleared browser, with manager approval or a vote
- 💾 Persistence: a server restart ends all games

## 🛠 Tech Stack

- **Backend Framework**: Python + FastAPI
- **Real-time Communication**: WebSockets (ASGI-compatible)
- **Frontend**: A static HTML test page
- **Tooling**: uv, Ruff, mypy, pytest

## 🚀 Getting Started

### Requirements

- [uv](https://docs.astral.sh/uv/), which installs the Python version in `.python-version` (currently 3.14) if needed

### Setup Instructions

```bash
git clone https://github.com/tomstroman/roomcode-poker.git
cd roomcode-poker
uv sync

# for developers:
uv run pre-commit install
```

`uv sync` creates and manages a virtual environment in `.venv/`, so there's no need to create or activate one yourself.

### Run the development server

```bash
uv run uvicorn app.main:fastapi_app --host 0.0.0.0 --port 8193 --reload
```

This serves:
- `POST /create-game/` for game creation
- WebSocket connections at `/ws/{code}/`
- A browser-based test page at `/play/pass-the-pebble/`

To try it, start the server and visit <http://localhost:8193/play/pass-the-pebble/>. 
Each browser remembers its identity for a room, so a second tab normally takes over from the first. To act as several players in one browser, give each tab its own profile with `?as=`:

```
http://localhost:8193/play/pass-the-pebble/?as=alice
http://localhost:8193/play/pass-the-pebble/?as=bob
```

## 🔄 Reconnection

- **Identity:** when a client first joins a room, the server gives it a secret token, which the page saves in `localStorage`. Sending that token back in the first `hello` message restores the same participant, including their seat and any manager role.
- **Disconnected players:** a dropped connection keeps the seat. When that player's turn comes up, a countdown runs (45 seconds by default, set when creating the game). When it ends, the game takes a default action for them and marks them away. Later turns are then taken immediately until they return.
- **Manager controls:** the manager can pause the countdown. While paused, they can resume it, restart it at full time, or mark the player away immediately. A player returning clears the countdown.
- **Everyone gone:** with no seated players connected, the game waits. A room with no connections at all is deleted after 30 minutes.
- **Returning players:** the late join rule only applies to newcomers. Someone reconnecting with their token gets their seat back under any rule, but giving up a seat on purpose means claiming one like a newcomer.
- **Before the game starts:** a disconnected player's seat is freed after 60 seconds.
- **Absent manager:** the role opens up after 60 seconds, and anyone can claim it. A pause left behind by that manager resumes counting down.

### Run the checks

These are the same checks CI runs:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy .
uv run pytest --cov
```

## 🔐 Deployment Notes

- Run behind Nginx as a reverse proxy
- Use TLS (e.g. Let's Encrypt)
- Consider Docker for isolated deployment
- Run a single worker process, because rooms live in that process's memory

## 📝 License

This project is licensed under the MIT License. See `LICENSE` for details.

---

MIT © 2025 [Thomas Stroman]
