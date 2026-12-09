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
- 🧩 A `Game` interface (`app/game/base.py`) for strictly turn-based games

Not built yet:
- 🃏 Poker: cards, betting, hand evaluation
- 🔄 Reconnection: a dropped connection currently loses its slot
- ✅ Player rejoin verification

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

To try it, start the server and visit <http://localhost:8193/play/pass-the-pebble/>. Open the page in multiple tabs to simulate multiple players.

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
