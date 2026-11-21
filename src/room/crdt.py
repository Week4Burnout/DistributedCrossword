"""
Crossword grid as a CRDT: one last-writer-wins (LWW) register per cell.

A cell's version is its Lamport stamp (counter, player_id). A change wins if its stamp
is greater than the stored one, so all players converge to the same grid no matter
in which order CELL_UPDATE messages arrive. Erasing writes "", so an older letter
that arrives late can't come back.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from src.common.clock import LamportClock, Stamp
from src.room.puzzle import Cell, Puzzle


@dataclass(frozen=True)
class Change:
    cell: Cell
    letter: str
    stamp: Stamp

Listener = Callable[[Cell, str], None]
LocalListener = Callable[[Change], None]

class Board:
    def __init__(self, puzzle: Puzzle, player_id: int) -> None:
        self.puzzle = puzzle
        self._clock = LamportClock(player_id)
        self._squares: dict[Cell, Change] = {}
        self._listeners: list[Listener] = []
        self._local_listeners: list[LocalListener] = []

    def get(self, cell: Cell) -> str:
        change = self._squares.get(cell)
        return change.letter if change else ""

    def write(self, cell: Cell, letter: str) -> Change | None:
        letter = letter.upper()
        self._check(cell, letter)
        if self.get(cell) == letter:
            return None
        change = Change(cell, letter, self._clock.tick())
        self._apply(change)
        for listener in self._local_listeners:
            listener(change)
        return change

    def merge(self, change: Change) -> None:
        """Apply a change from another player. It only wins if its stamp is higher."""
        self._check(change.cell, change.letter)
        self._clock.observe(change.stamp)
        self._apply(change)

    def snapshot(self) -> list[Change]:
        """The whole board as changes, for a player who joins. They merge each one."""
        return list(self._squares.values())

    def add_listener(self, listener: Listener) -> None:
        """Register a function to call after every change, whoever made it."""
        self._listeners.append(listener)

    def add_local_listener(self, listener: LocalListener) -> None:
        """Register a function to call with every change this player makes, not received ones."""
        self._local_listeners.append(listener)

    def _apply(self, change: Change) -> None:
        current = self._squares.get(change.cell)
        if current is not None and current.stamp >= change.stamp:
            return  # older than what this square has, or a duplicate
        self._squares[change.cell] = change
        old_letter = current.letter if current else ""
        if change.letter != old_letter:
            for listener in self._listeners:
                listener(change.cell, change.letter)

    def _check(self, cell: Cell, letter: str) -> None:
        if not self.puzzle.is_open(cell):
            raise ValueError(f"{cell} is not a white square")
        if letter and not (len(letter) == 1 and "A" <= letter <= "Z"):
            raise ValueError(f"not a single letter A-Z: {letter!r}")


def change_to_payload(change: Change) -> dict:
    """A Change as a CELL_UPDATE payload."""
    row, col = change.cell
    return {"row": row, "col": col, "letter": change.letter,
            "lamport": change.stamp.counter, "player_id": change.stamp.player_id}


def change_from_payload(p: dict) -> Change:
    return Change((int(p["row"]), int(p["col"])), str(p["letter"]),
                  Stamp(int(p["lamport"]), int(p["player_id"])))
