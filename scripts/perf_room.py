"""
One whole room (3 headless players) in a single process, for the multi-room measurement.

Started by scripts/measure_rooms.py, one process per room:

    uv run python -m scripts.perf_room <server ip:port> <room number>

The players of room r listen on 127.1.<r>.1, .2 and .3 (port 8765), r = 0..254. Keeping a room's
players in one process lets one machine run many rooms; latencies inside the room are
measured with this process's monotonic clock.

Commands on stdin (JSON lines): setup, type, stop. Results on stdout (JSON lines).
"""

import asyncio
import json
import logging
import statistics
import sys
import time

from src.common import messages as M
from src.common.log import start_logging
from src.common.transport import Transport, parse_address
from src.room.bully import BullyElection
from src.room.membership import Room
from scripts.perf_player import (PUZZLE_FILE, load_puzzle, load_puzzle_by_id, puzzle_ids,
                                 open_cells, next_letter)

PLAYERS = 3


def emit(**event):
    event["t"] = time.monotonic_ns()
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def ms(ns):
    return ns / 1e6


async def make_player(address, server, name, received):
    transport = Transport(address)
    room = Room(transport, load_puzzle(PUZZLE_FILE), server, name)
    room.puzzle_ids = puzzle_ids
    room.load_puzzle = load_puzzle_by_id
    bully = BullyElection(transport, room)
    room.register_handlers()
    bully.register_handlers()
    room.on_host_lost = bully.start_election

    original = room._on_cell_update

    async def on_cell_update(msg, reply):
        p = msg["payload"]
        received.append((p["player_id"], p["lamport"], time.monotonic_ns()))
        await original(msg, reply)
    transport.register_handler(M.CELL_UPDATE, on_cell_update)

    await transport.start()
    return room, transport


async def main():
    server = parse_address(sys.argv[1], 9000)
    number = int(sys.argv[2])
    start_logging("perf-room", ("127.0.0.1", 20000 + number))
    logging.getLogger().setLevel(logging.WARNING)

    received = []
    players = []
    for i in range(PLAYERS):
        ip = f"127.1.{number}.{i + 1}"          # room numbers 0..254
        room, transport = await make_player((ip, 8765), server, f"r{number}p{i}", received)
        players.append((room, transport))
    emit(ev="ready")

    reader = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    while line := await reader.readline():
        cmd = json.loads(line)
        try:
            if cmd["cmd"] == "setup":
                # The host creates the room, the two others join: two server round trips each.
                t0 = time.monotonic_ns()
                code = await players[0][0].create(capacity=PLAYERS)
                t1 = time.monotonic_ns()
                joins = []
                for room, _ in players[1:]:
                    s = time.monotonic_ns()
                    await room.join(code)
                    joins.append(ms(time.monotonic_ns() - s))
                emit(ev="setup", create_ms=ms(t1 - t0), join_ms=joins, code=code)

            elif cmd["cmd"] == "type":
                # Player 1 types `rate` letters per second for `duration` seconds.
                await asyncio.sleep(0.5)
                received.clear()
                writer = players[1][0]
                cells = open_cells(writer.puzzle)
                sent = {}
                interval = 1 / cmd["rate"]
                end = time.monotonic() + cmd["duration"]
                i = 0
                while time.monotonic() < end:
                    cell = cells[i % len(cells)]
                    change = writer.board.write(cell, next_letter(writer.board.get(cell)))
                    if change is not None:
                        sent[(change.stamp.player_id, change.stamp.counter)] = time.monotonic_ns()
                    i += 1
                    await asyncio.sleep(interval)
                await asyncio.sleep(1.0)
                lat = [ms(t - sent[(pid, lam)]) for pid, lam, t in received if (pid, lam) in sent]
                lat.sort()
                boards = [sorted((c, r.board.get(c)) for c in cells) for r, _ in players]
                emit(ev="typed", sent=len(sent), delivered=len(lat),
                     expected=len(sent) * (PLAYERS - 1),
                     mean=statistics.mean(lat) if lat else None,
                     p95=lat[int(0.95 * (len(lat) - 1))] if lat else None,
                     converged=all(b == boards[0] for b in boards))

            elif cmd["cmd"] == "stop":
                for _, transport in players:
                    await transport.stop()
                emit(ev="stopped")
                return
        except Exception as error:
            emit(ev="error", cmd=cmd["cmd"], error=repr(error))


if __name__ == "__main__":
    asyncio.run(main())