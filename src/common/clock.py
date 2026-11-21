"""Lamport clock. Stamps are (counter, player_id), so any two stamps are ordered."""

from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class Stamp:
    counter: int
    player_id: int


class LamportClock:
    def __init__(self, player_id: int) -> None:
        self.player_id = player_id
        self._counter = 0

    def tick(self) -> Stamp:
        self._counter += 1
        return Stamp(self._counter, self.player_id)

    def observe(self, stamp: Stamp) -> None:
        self._counter = max(self._counter, stamp.counter)
