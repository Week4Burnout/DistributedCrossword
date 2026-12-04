# DistributedCrossword

A multiplayer live crossword. Players create or join a room with a room code and
solve the same puzzle together in real time.

University of Helsinki — Distributed Systems (CSM13001) group project, fall 2026.
Team: Uyen Hoang, Eero Jantunen, Yuchen Song.

## How it works

- **Server** (`src/server/`) — a single room manager. It creates rooms, keeps an
  in-memory room table, and tells a joining player the host's address. One process.
- **Room** (`src/room/`) — the players of a room form a peer-to-peer mesh:
  - The shared grid is a **CRDT** (last-writer-wins per cell), so edits from different
    players always converge (`crdt.py`).
  - One player is the **host** and talks to the server. If the host leaves, a new one
    is chosen by a **Bully election** (lowest player id wins) (`bully.py`).
  - **Failure detection lives in the transport**: websocket pings keep connections
    alive, and a dropped connection fires the disconnect listeners (`src/common/transport.py`).
  - `presence.py` tracks each player's cursor; `ui.py` is a Textual terminal UI.

## Requirements

- Python >= 3.12
- [uv](https://docs.astral.sh/uv/) (manages the virtual environment and dependencies)

Dependencies: `textual`, `websockets` (dev: `pytest`, `pytest-asyncio`).

## Running

Run everything from the repository root.

Start the server (default address `127.0.0.1:9000`):

```sh
uv run python -m src.server.main [address]
```

Start a player (one process per player):

```sh
uv run python -m src.room.main
```

In the UI, enter your own address and the server address, then create a room (you get a
room code) or join an existing one with its code.

## Tests

```sh
uv run pytest
```

## Logs

Each process logs its important events to its own file, `logs/<role>-<ip>_<port>.log`,
e.g. `logs/player-127.0.0.2_8765.log` or `logs/server-127.0.0.1_9000.log`:

- **Transport** — connections opened and closed (with the reason, e.g. a ping timeout),
  failed sends, and messages that can't be decoded or have no handler.
- **Room** — creating, joining and leaving a room, host changes, and every cell change
  sent or received. A warning is logged if a cursor update claims to come from another player.
- **Bully election** — who is asked, who answers, who wins, and when an election restarts.
- **Server** — rooms created, closed, started or completed, player count changes, host
  changes (with the new epoch), rejected joins, and warnings for ignored updates. When
  the connection to a room's host is lost, the room waits 30 s for a new host to
  register; if none does, everyone in it is gone and it is closed as abandoned.

Cursor moves and room-finder requests are not logged.

## Project layout

```
src/common/   messages.py (message contract), transport.py, clock.py, log.py
src/server/   main.py, room_manager.py, room_registry.py
src/room/     main.py, membership.py, crdt.py, bully.py, presence.py, puzzle.py, ui.py
tests/        pytest suite
scripts/      local launch, svm deploy, kill a node, latency measurement
config/       node addresses
architecture/ large-scale design notes
```
