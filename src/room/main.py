"""
Start the player client (run from the repository root, with a server running):

    uv run python -m src.room.main
"""

import asyncio
import functools
import sys
from pathlib import Path

from src.common.transport import Transport
from src.room.bully import BullyElection
from src.room.membership import Room
from src.room.puzzle import Puzzle, PuzzleError, load_puzzle
from src.room.ui import CrosswordApp

PUZZLE_DIR = Path(__file__).parent / "puzzles"
PUZZLE_FILE = PUZZLE_DIR / "og-puzzle.json"


def puzzle_ids() -> list[str]:
    """Ids (file names without .json) of all puzzles in the puzzles folder."""
    return sorted(path.stem for path in PUZZLE_DIR.glob("*.json"))


def load_puzzle_by_id(puzzle_id: str) -> Puzzle:
    return load_puzzle(PUZZLE_DIR / f"{puzzle_id}.json")


async def open_room(puzzle: Puzzle, address, server_address, name: str) -> Room:
    """Start listening at `address`, with a Room that is ready to create or join."""
    transport = Transport(address)
    room = Room(transport, puzzle, server_address, name)
    room.puzzle_ids = puzzle_ids
    room.load_puzzle = load_puzzle_by_id
    bully = BullyElection(transport, room)
    room.register_handlers()
    bully.register_handlers()
    room.on_host_lost = bully.start_election
    await transport.start()
    return room


async def close_room(room: Room) -> None:
    await room.leave()
    await room.node.stop()


async def run(puzzle: Puzzle) -> None:
    app = CrosswordApp(puzzle, functools.partial(open_room, puzzle))
    try:
        await app.run_async()
    finally:
        if app.room is not None:
            await close_room(app.room)


def main() -> None:
    try:
        puzzle = load_puzzle(PUZZLE_FILE)
    except PuzzleError as error:
        sys.exit(f"error: {error}")

    asyncio.run(run(puzzle))


if __name__ == "__main__":
    main()
