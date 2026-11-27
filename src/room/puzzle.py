from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

BLOCK = "#"
ACROSS = "across"
DOWN = "down"
DIRECTIONS = (ACROSS, DOWN)

# (row step, column step) from one square of a word to the next.
STEP = {ACROSS: (0, 1), DOWN: (1, 0)}

Cell = tuple[int, int]  # (row, column), counted from the top-left corner


class PuzzleError(ValueError):
    """The puzzle file is missing, malformed, or its clues don't match the grid."""


def other_direction(direction: str) -> str:
    return DOWN if direction == ACROSS else ACROSS


@dataclass(frozen=True)
class Entry:
    """One word of the puzzle, for example 1 Across."""

    number: int
    direction: str  # ACROSS or DOWN
    cells: tuple[Cell, ...]  # the word's squares in reading order
    clue: str

    @property
    def label(self) -> str:
        """Human-readable name, e.g. "1 Across"."""
        return f"{self.number} {self.direction.capitalize()}"


class Puzzle:
    """The grid's shape, its clue numbers and its words (entries) with their clues."""

    def __init__(
        self, title: str, grid: list[str], clues: dict[str, dict[str, str]], puzzle_id: str = ""
    ) -> None:
        self.id = puzzle_id  # the puzzle file's name without ".json"; players exchange this
        self.title = title
        self.solution = grid  # the answer, row by row; BLOCK marks black squares
        self.rows = len(grid)
        self.cols = len(grid[0])
        self.numbers: dict[Cell, int] = {}  # clue number printed in a square
        self.entries: list[Entry] = []  # all Across words by number, then all Down words
        self._entry_index: dict[tuple[Cell, str], Entry] = {}
        self._number_words(clues)

    # --- queries ---------------------------------------------------------------

    def in_bounds(self, cell: Cell) -> bool:
        row, col = cell
        return 0 <= row < self.rows and 0 <= col < self.cols

    def is_block(self, cell: Cell) -> bool:
        row, col = cell
        return self.solution[row][col] == BLOCK

    def is_open(self, cell: Cell) -> bool:
        """True for a white square, i.e. one that can hold a letter."""
        return self.in_bounds(cell) and not self.is_block(cell)

    def is_solved(self, letter_at) -> bool:
        """True if `letter_at(cell)` gives the right letter in every white square."""
        return all(
            letter_at((row, col)).upper() == char
            for row, line in enumerate(self.solution)
            for col, char in enumerate(line)
            if char != BLOCK
        )

    def entry_at(self, cell: Cell, direction: str) -> Entry | None:
        """The word running in `direction` through `cell`, if there is one."""
        return self._entry_index.get((cell, direction))

    # --- numbering ---------------------------------------------------------------

    def _starts_word(self, cell: Cell, direction: str) -> bool:
        """A word starts where a white square has no white square before it but one after it."""
        row, col = cell
        d_row, d_col = STEP[direction]
        return (
            self.is_open(cell)
            and not self.is_open((row - d_row, col - d_col))
            and self.is_open((row + d_row, col + d_col))
        )

    def _word_cells(self, start: Cell, direction: str) -> tuple[Cell, ...]:
        d_row, d_col = STEP[direction]
        cells = []
        row, col = start
        while self.is_open((row, col)):
            cells.append((row, col))
            row, col = row + d_row, col + d_col
        return tuple(cells)

    def _number_words(self, clues: dict[str, dict[str, str]]) -> None:
        """Number the squares where words start and pair every word with its clue."""
        problems = []
        number = 0
        for row in range(self.rows):
            for col in range(self.cols):
                starts = [d for d in DIRECTIONS if self._starts_word((row, col), d)]
                if not starts:
                    continue
                number += 1
                self.numbers[(row, col)] = number
                for direction in starts:
                    clue = clues.get(direction, {}).get(str(number))
                    if clue is None:
                        problems.append(f"no clue for {number} {direction}")
                        continue
                    self.entries.append(
                        Entry(number, direction, self._word_cells((row, col), direction), clue)
                    )

        known = {(e.direction, str(e.number)) for e in self.entries}
        for direction, by_number in clues.items():
            for key in by_number:
                if (direction, key) not in known:
                    problems.append(f"clue {key} {direction} has no matching word in the grid")
        if problems:
            raise PuzzleError("; ".join(problems))

        self.entries.sort(key=lambda e: (DIRECTIONS.index(e.direction), e.number))
        for entry in self.entries:
            for cell in entry.cells:
                self._entry_index[(cell, entry.direction)] = entry


def load_puzzle(path: str | Path) -> Puzzle:
    """Read a puzzle file and check that it is well formed (see the module docstring)."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise PuzzleError(f"{path}: {error}") from error

    if not isinstance(data, dict):
        raise PuzzleError(f"{path}: expected a JSON object")

    grid = data.get("grid")
    if not (isinstance(grid, list) and grid and all(isinstance(r, str) and r for r in grid)):
        raise PuzzleError(f"{path}: 'grid' must be a non-empty list of row strings")
    grid = [row.upper() for row in grid]
    if len({len(row) for row in grid}) != 1:
        raise PuzzleError(f"{path}: all grid rows must have the same length")
    for row in grid:
        for char in row:
            if char != BLOCK and not ("A" <= char <= "Z"):
                raise PuzzleError(f"{path}: grid may only contain letters A-Z and '{BLOCK}'")

    clues = data.get("clues")
    if not isinstance(clues, dict) or not set(clues) <= set(DIRECTIONS):
        raise PuzzleError(f"{path}: 'clues' must be an object with 'across' and 'down'")

    try:
        return Puzzle(str(data.get("title", path.stem)), grid, clues, path.stem)
    except PuzzleError as error:
        raise PuzzleError(f"{path}: {error}") from None
