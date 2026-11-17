"""
Crossword grid as a CRDT: one last-writer-wins (LWW) register per cell.

A cell's version is (lamport, player_id). An update wins if its version is
greater than the stored one, so all players converge to the same grid no matter
in which order CELL_UPDATE messages arrive.

Used by: membership.py (snapshot for JOIN_ACCEPT), ui.py (display, local edits).
"""


class CrosswordGrid:
    def __init__(self, rows, cols, player_id, clock):
        """clock is the Node's LamportClock."""
        self.rows = rows
        self.cols = cols
        self.player_id = player_id
        self.clock = clock

    def local_edit(self, row, col, letter):
        """
        Apply an edit made by this player and return the CELL_UPDATE payload
        to broadcast. letter "" clears the cell.
        """
        raise NotImplementedError

    def apply(self, payload):
        """Merge a received CELL_UPDATE payload. Returns True if the grid changed."""
        raise NotImplementedError

    def get(self, row, col):
        """Current letter in a cell ("" if empty)."""
        raise NotImplementedError

    def snapshot(self):
        """Whole grid incl. versions, JSON-serialisable (sent in JOIN_ACCEPT)."""
        raise NotImplementedError

    def load(self, snapshot):
        """Merge a snapshot into this grid (used when joining)."""
        raise NotImplementedError

    def is_full(self):
        """True when every playable cell has a letter."""
        raise NotImplementedError
