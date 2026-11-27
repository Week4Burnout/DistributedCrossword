"""
Tracks which player is on what square according to lamport clock and id, similarly as crdt
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from src.common.clock import LamportClock, Stamp
from src.room.puzzle import Cell


@dataclass(frozen=True)
class Position:
    cell: Cell
    stamp: Stamp

    @property
    def player_id(self) -> int:
        return self.stamp.player_id


class Presence:
    """Which square every player is on. Stamped like letters, so all players agree who
    moved onto a square last."""

    def __init__(self, player_id: int) -> None:
        self.player_id = player_id
        self._clock = LamportClock(player_id)
        self._positions: dict[int, Position] = {}
        self._listeners: list[Callable[[], None]] = []
        self._local_listeners: list[Callable[[Position], None]] = []

    def move(self, cell: Cell) -> Position:
        """This player moved onto `cell`."""
        position = Position(cell, self._clock.tick())
        self._positions[self.player_id] = position
        for listener in self._local_listeners:
            listener(position)
        self._changed()
        return position

    def merge(self, position: Position) -> None:
        """Another player moved."""
        self._clock.observe(position.stamp)
        current = self._positions.get(position.player_id)
        if current is None or position.stamp > current.stamp:
            self._positions[position.player_id] = position
            self._changed()

    def remove(self, player_id: int) -> None:
        if self._positions.pop(player_id, None) is not None:
            self._changed()

    def mine(self) -> Position | None:
        return self._positions.get(self.player_id)

    def last_arrived(self, cell: Cell, ignore: int | None = None) -> int | None:
        """The player who moved onto `cell` most recently, of those still on it."""
        here = [p for p in self._positions.values() if p.cell == cell and p.player_id != ignore]
        return max(here, key=lambda p: p.stamp).player_id if here else None

    def add_listener(self, listener: Callable[[], None]) -> None:
        """Register a function to call whenever anyone's position changes."""
        self._listeners.append(listener)

    def add_local_listener(self, listener: Callable[[Position], None]) -> None:
        """Register a function to call with every move this player makes."""
        self._local_listeners.append(listener)

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()


def position_to_payload(position: Position) -> dict:
    """A Position as a CURSOR payload."""
    row, col = position.cell
    return {"row": row, "col": col, "lamport": position.stamp.counter,
            "player_id": position.player_id}


def position_from_payload(p: dict) -> Position:
    return Position((int(p["row"]), int(p["col"])), Stamp(int(p["lamport"]), int(p["player_id"])))
