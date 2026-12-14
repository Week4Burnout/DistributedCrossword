"""
One headless player for the performance measurements (no Textual UI).

Started by scripts/measure_performance.py, one process per player:

    uv run python -m scripts.perf_player <own ip:port> <server ip:port> <name>

It reads commands as JSON lines on stdin and prints events as JSON lines on stdout.
Every event carries "t" = time.monotonic_ns() when it happened. The monotonic clock is
shared by all processes on one machine, so events of different players can be compared
directly; across machines it can't (see the report, section Performance).

Commands: create, join, write, burst, dump, leave.
Events:   ready, created, joined, sent, recv, peer_left, host, registered, dump, error.
"""

import asyncio
import hashlib
import json
import logging
import sys
import time

from src.common import messages as M
from src.common.log import start_logging
from src.common.transport import Transport, parse_address
from src.room.bully import BullyElection
from src.room.membership import Room
from src.room.puzzle import load_puzzle

# Same as src/room/main.py, which can't be imported here because it pulls in the UI.
from pathlib import Path
PUZZLE_DIR = Path(__file__).parent.parent / "src" / "room" / "puzzles"
PUZZLE_FILE = PUZZLE_DIR / "og-puzzle.json"


def puzzle_ids():
    return sorted(path.stem for path in PUZZLE_DIR.glob("*.json"))


def load_puzzle_by_id(puzzle_id):
    return load_puzzle(PUZZLE_DIR / f"{puzzle_id}.json")


def emit(**event):
    event["t"] = time.monotonic_ns()
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def open_cells(puzzle):
    return [(r, c) for r in range(puzzle.rows) for c in range(puzzle.cols)
            if puzzle.is_open((r, c))]


def next_letter(letter):
    return chr(ord("A") + (ord(letter) - ord("A") + 1) % 26) if letter else "A"


async def main():
    address = parse_address(sys.argv[1], 8765)
    server = parse_address(sys.argv[2], 9000)
    name = sys.argv[3]
    start_logging("perf-player", address)
    logging.getLogger().setLevel(logging.WARNING)   # keep logging out of the timings

    transport = Transport(address)
    room = Room(transport, load_puzzle(PUZZLE_FILE), server, name)
    room.puzzle_ids = puzzle_ids
    room.load_puzzle = load_puzzle_by_id
    bully = BullyElection(transport, room)
    room.register_handlers()
    bully.register_handlers()
    room.on_host_lost = bully.start_election

    # Wrap handlers so that every received letter, lost peer and host change is timed.
    original_cell_update = room._on_cell_update

    async def on_cell_update(msg, reply):
        p = msg["payload"]
        emit(ev="recv", lamport=p["lamport"], pid=p["player_id"], by=room.player_id)
        await original_cell_update(msg, reply)
    transport.register_handler(M.CELL_UPDATE, on_cell_update)

    original_peer_left = room.on_peer_left

    async def on_peer_left(peer_id):
        if peer_id in room.peers():
            emit(ev="peer_left", peer=peer_id, by=room.player_id, was_host=peer_id == room.host_id())
        await original_peer_left(peer_id)
    room.on_peer_left = on_peer_left

    original_register_ok = room._on_register_host_ok

    async def on_register_ok(msg, reply):
        emit(ev="registered", by=room.player_id, epoch=msg["payload"]["epoch"])
        await original_register_ok(msg, reply)
    transport.register_handler(M.REGISTER_HOST_OK, on_register_ok)

    last_host = [None]

    def on_room_change():
        if room.in_room and room.host_id() != last_host[0]:
            last_host[0] = room.host_id()
            emit(ev="host", host=room.host_id(), by=room.player_id)
    room.add_listener(on_room_change)

    await transport.start()
    emit(ev="ready")

    def write(cell, letter):
        change = room.board.write(cell, letter)
        if change is not None:
            emit(ev="sent", lamport=change.stamp.counter, pid=change.stamp.player_id)

    reader = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    while line := await reader.readline():
        cmd = json.loads(line)
        try:
            match cmd["cmd"]:
                case "create":
                    code = await room.create(capacity=cmd.get("capacity"))
                    emit(ev="created", code=code)
                case "join":
                    t0 = time.monotonic_ns()
                    await room.join(cmd["code"])
                    emit(ev="joined", start=t0, player_id=room.player_id,
                         snapshot=len(room.board.snapshot()))
                case "write":
                    write(tuple(cmd["cell"]), cmd["letter"])
                case "burst":
                    # n writes over the open squares, `interval` seconds apart
                    cells = open_cells(room.puzzle)
                    for i in range(cmd["n"]):
                        cell = cells[i % len(cells)]
                        write(cell, next_letter(room.board.get(cell)))
                        await asyncio.sleep(cmd.get("interval", 0))
                    emit(ev="burst_done")
                case "dump":
                    grid = sorted((c, room.board.get(c)) for c in open_cells(room.puzzle))
                    digest = hashlib.sha256(json.dumps(grid).encode()).hexdigest()[:12]
                    emit(ev="dump", by=room.player_id, digest=digest, host=room.host_id(),
                         peers=sorted(room.peers()))
                case "leave":
                    await room.leave()
                    await transport.stop()
                    emit(ev="left")
                    return
        except Exception as error:      # report and keep going
            emit(ev="error", cmd=cmd["cmd"], error=repr(error))


if __name__ == "__main__":
    asyncio.run(main())