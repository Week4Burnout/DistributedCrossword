from __future__ import annotations

from pathlib import Path

from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Button, Footer, Header, Input, Static

from src.common import messages as M
from src.common.log import start_logging
from src.common.transport import PLAYER_PORT, SERVER_PORT, parse_address
from src.room.crdt import Board
from src.room.membership import Room, RoomError
from src.room.presence import Presence
from src.room.puzzle import ACROSS, DOWN, Cell, Entry, Puzzle, other_direction

ROOM_CAPACITY = 8  # players in a room created from this screen

# Each square is drawn CELL_WIDTH characters wide and CELL_HEIGHT lines tall
# (one line for the clue number, one for the letter), with grid lines in between.
CELL_WIDTH = 3
CELL_HEIGHT = 2

# Colours. The squares look like paper whatever the terminal's colour theme is.
LINE_COLOR = "#8a8a8a"
LETTER_COLOR = "#111111"
NUMBER_COLOR = "#555555"
SQUARE_BACKGROUND = "#e4e4e4"
WORD_BACKGROUND = "#a9cdf5"  # squares of the selected word
CURSOR_BACKGROUND = "#f5c84c"  # the square that typing writes into
BLOCK_BACKGROUND = "#1b1b1b"
PLAYER_COLORS = ["#ef8a8a", "#8fd18f", "#c4a3f0", "#6fd0c4", "#f5a66b", "#f29ad8", "#b9c46a"]


def player_color(player_id: int) -> str:
    return PLAYER_COLORS[player_id % len(PLAYER_COLORS)]


class CrosswordGrid(Widget, can_focus=True):
    """The crossword grid with a cursor. Typing a letter writes it into the board."""

    BINDINGS = [
        Binding("up", "move(-1, 0)", show=False),
        Binding("down", "move(1, 0)", show=False),
        Binding("left", "move(0, -1)", show=False),
        Binding("right", "move(0, 1)", show=False),
        Binding("space", "switch_direction", "Across/Down"),
        Binding("tab", "jump_word(1)", "Next word"),
        Binding("shift+tab", "jump_word(-1)", "Previous word", show=False),
        Binding("backspace", "erase", "Erase"),
    ]

    class SelectionChanged(Message):
        """The selected word changed because the cursor moved or the direction switched."""

        def __init__(self, word: Entry | None) -> None:
            super().__init__()
            self.word = word

    def __init__(self, puzzle: Puzzle, board: Board, presence: Presence) -> None:
        super().__init__()
        self.puzzle = puzzle
        self.board = board
        self.presence = presence
        first_word = puzzle.entries[0]
        self.cursor: Cell = first_word.cells[0]
        self.direction: str = first_word.direction
        board.add_listener(lambda cell, letter: self.refresh())
        presence.add_listener(self.refresh)

    def on_mount(self) -> None:
        self.styles.width = self.puzzle.cols * (CELL_WIDTH + 1) + 1
        self.styles.height = self.puzzle.rows * (CELL_HEIGHT + 1) + 1
        self.presence.move(self.cursor)

    @property
    def selected_word(self) -> Entry | None:
        return self.puzzle.entry_at(self.cursor, self.direction)

    # --- selection -------------------------------------------------------------------

    def select(self, cell: Cell, direction: str) -> None:
        """Put the cursor on a square, reading in `direction` if a word runs that way."""
        if self.puzzle.entry_at(cell, direction) is None:
            direction = other_direction(direction)  # e.g. a square that is only in a Down word
        moved = cell != self.cursor
        self.cursor, self.direction = cell, direction
        if moved:
            self.presence.move(cell)
        self.refresh()
        self.post_message(self.SelectionChanged(self.selected_word))

    def step_in_word(self, step: int) -> None:
        """Move `step` squares forwards (or backwards) along the selected word, staying inside it."""
        word = self.selected_word
        if word is None:
            return
        index = word.cells.index(self.cursor) + step
        if 0 <= index < len(word.cells):
            self.select(word.cells[index], self.direction)

    # --- keys and mouse ----------------------------------------------------------------

    def on_key(self, event: events.Key) -> None:
        """Letter keys write into the board. Other keys are handled through BINDINGS."""
        char = event.character
        if char is not None and len(char) == 1 and char.isascii() and char.isalpha():
            event.stop()
            self.board.write(self.cursor, char.upper())
            self.step_in_word(1)

    def action_move(self, d_row: int, d_col: int) -> None:
        """Arrow keys: jump to the next white square that way, reading in the arrow's direction."""
        direction = ACROSS if d_col else DOWN
        row, col = self.cursor
        while self.puzzle.in_bounds((row + d_row, col + d_col)):
            row, col = row + d_row, col + d_col
            if self.puzzle.is_open((row, col)):
                self.select((row, col), direction)
                return
        self.select(self.cursor, direction)  # at the edge: stay, but switch direction

    def action_switch_direction(self) -> None:
        """Space: switch between the Across and the Down word through the cursor, if both exist."""
        other = other_direction(self.direction)
        if self.puzzle.entry_at(self.cursor, other) is not None:
            self.select(self.cursor, other)

    def action_jump_word(self, step: int) -> None:
        """Tab / Shift+Tab: go to the first square of the next / previous word."""
        words = self.puzzle.entries
        current = self.selected_word
        if current in words:
            target = words[(words.index(current) + step) % len(words)]
        else:
            target = words[0] if step > 0 else words[-1]
        self.select(target.cells[0], target.direction)

    def action_erase(self) -> None:
        """Backspace: clear this square, or the previous one if this square is already empty."""
        if not self.board.get(self.cursor):
            self.step_in_word(-1)
        self.board.write(self.cursor, "")

    def on_click(self, event: events.Click) -> None:
        """Clicking a square selects it. Clicking the cursor's square switches Across/Down."""
        offset = event.get_content_offset(self)
        if offset is None or offset.x % (CELL_WIDTH + 1) == 0 or offset.y % (CELL_HEIGHT + 1) == 0:
            return  # outside the grid, or on a grid line
        cell = (offset.y // (CELL_HEIGHT + 1), offset.x // (CELL_WIDTH + 1))
        if not self.puzzle.is_open(cell):
            return
        if cell == self.cursor:
            self.action_switch_direction()
        else:
            self.select(cell, self.direction)

    # --- drawing -----------------------------------------------------------------------

    def render(self) -> Text:
        word = self.selected_word
        word_cells = set(word.cells) if word else set()
        # Another player on our own square shows as a coloured border around it.
        visitor = self.presence.last_arrived(self.cursor, ignore=self.presence.player_id)
        border = player_color(visitor) if visitor is not None else None
        lines = []
        for row in range(self.puzzle.rows + 1):
            lines.append(self._grid_line(row, border))
            if row < self.puzzle.rows:
                for part in range(CELL_HEIGHT):  # 0 = clue-number line, 1 = letter line
                    lines.append(self._square_row(row, part, word_cells, border))
        return Text("\n").join(lines)

    def _grid_line(self, row: int, border: str | None) -> Text:
        """The horizontal grid line above `row`, e.g. ├───┼───┤."""
        if row == 0:
            left, middle, right = "┌┬┐"
        elif row == self.puzzle.rows:
            left, middle, right = "└┴┘"
        else:
            left, middle, right = "├┼┤"
        line = Text()
        for col in range(self.puzzle.cols + 1):
            corner = left if col == 0 else right if col == self.puzzle.cols else middle
            line.append(corner, self._line_style(
                border, (row - 1, col - 1), (row - 1, col), (row, col - 1), (row, col)))
            if col < self.puzzle.cols:
                line.append("─" * CELL_WIDTH, self._line_style(border, (row - 1, col), (row, col)))
        return line

    def _square_row(self, row: int, part: int, word_cells: set[Cell], border: str | None) -> Text:
        """One text line through a row of squares, with the │ lines between them."""
        line = Text()
        for col in range(self.puzzle.cols):
            line.append("│", self._line_style(border, (row, col - 1), (row, col)))
            line.append(*self._square_line((row, col), part, word_cells))
        line.append("│", self._line_style(border, (row, self.puzzle.cols - 1)))
        return line

    def _line_style(self, border: str | None, *touching: Cell) -> str:
        """Style of a piece of grid line that touches the given squares."""
        if border is not None and self.cursor in touching:
            return f"bold {border}"
        return LINE_COLOR

    def _square_line(self, cell: Cell, part: int, word_cells: set[Cell]) -> tuple[str, str]:
        """Text and style of one line of one square."""
        if self.puzzle.is_block(cell):
            return " " * CELL_WIDTH, f"on {BLOCK_BACKGROUND}"
        visitor = self.presence.last_arrived(cell, ignore=self.presence.player_id)
        if cell == self.cursor:
            background = CURSOR_BACKGROUND
        elif visitor is not None:
            background = player_color(visitor)
        elif cell in word_cells:
            background = WORD_BACKGROUND
        else:
            background = SQUARE_BACKGROUND
        if part == 0:
            number = self.puzzle.numbers.get(cell, "")
            return f"{number:<{CELL_WIDTH}}", f"{NUMBER_COLOR} on {background}"
        return f"{self.board.get(cell):^{CELL_WIDTH}}", f"bold {LETTER_COLOR} on {background}"


class ClueList(Static):
    """All clues, Across then Down, with the selected word's clue highlighted."""

    def __init__(self, puzzle: Puzzle) -> None:
        super().__init__()
        self.puzzle = puzzle

    def show(self, selected: Entry | None) -> None:
        text = Text()
        for direction in (ACROSS, DOWN):
            text.append(f"{direction.upper()}\n", style="bold")
            for word in self.puzzle.entries:
                if word.direction == direction:
                    style = "reverse" if word == selected else ""
                    text.append(f"{word.number:>2}  {word.clue}\n", style=style)
            text.append("\n")
        text.rstrip()
        self.update(text)


class PlayerList(Static):
    """Everyone in the room, each name in that player's colour."""

    def __init__(self, room: Room) -> None:
        super().__init__()
        self.room = room

    def on_mount(self) -> None:
        self.room.add_listener(self.show)
        self.show()

    def on_unmount(self) -> None:
        self.room.remove_listener(self.show)

    def show(self) -> None:
        text = Text("PLAYERS\n", style="bold")
        for player_id, name in self.room.names().items():
            text.append(f"■ {name or f'Player {player_id}'}", style=f"bold {player_color(player_id)}")
            if player_id == self.room.player_id:
                text.append(" (you)")
            if player_id == self.room.host_id():
                text.append(" (host)")
            text.append("\n")
        text.rstrip()
        self.update(text)


class JoinScreen(Screen):
    """Create a room, or join one with its room code."""

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="join-form"):
            yield Static("Your name")
            yield Input(placeholder="e.g. Alice", id="name")
            yield Static("Your address, which the other players connect to")
            yield Input(placeholder="e.g. 127.0.0.2", id="address")
            yield Static("The server's address")
            yield Input(value="127.0.0.1", id="server-address")
            yield Static("The room code, if you are joining a room")
            yield Input(placeholder="e.g. K7QXM", id="room-code")
            with Horizontal(id="join-buttons"):
                yield Button("Join room", id="join", variant="primary")
                yield Button("Create room", id="create")
            yield Static(id="status")
        yield Footer()

    @on(Button.Pressed, "#join")
    def join_pressed(self) -> None:
        self.enter_room(self.value("#room-code"))

    @on(Button.Pressed, "#create")
    def create_pressed(self) -> None:
        self.enter_room(room_code=None)

    @work
    async def enter_room(self, room_code: str | None) -> None:
        """Runs as a worker, so the screen keeps working while the network is slow."""
        if not self.value("#address") or not self.value("#server-address") or room_code == "":
            self.show_status("Fill in both addresses, and the room code to join a room.")
            return
        try:
            address = parse_address(self.value("#address"), PLAYER_PORT)
            server_address = parse_address(self.value("#server-address"), SERVER_PORT)
        except ValueError as error:
            self.show_status(f"That didn't work: {error}")
            return

        log_file = start_logging(address[0])
        self.set_buttons_disabled(True)
        self.show_status("Joining..." if room_code else "Creating a room...")
        room = None
        try:
            room = await self.app.open_room(address, server_address, self.value("#name"))
            if room_code:
                await room.join(room_code)
            else:
                await room.create(capacity=ROOM_CAPACITY)
                await room.start_game(room.puzzle.id)  # the room is "ongoing" from here
        except (OSError, RoomError) as error:
            if room is not None:
                await room.node.stop()  # so this address can be tried again
            self.show_status(f"That didn't work: {error}")
            self.set_buttons_disabled(False)
            return

        self.app.room = room
        self.app.switch_screen(GameScreen(room, log_file))

    def value(self, selector: str) -> str:
        return self.query_one(selector, Input).value.strip()

    def show_status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    def set_buttons_disabled(self, disabled: bool) -> None:
        for button in self.query(Button):
            button.disabled = disabled


class GameScreen(Screen):
    def __init__(self, room: Room, log_file: Path) -> None:
        super().__init__()
        self.room = room
        self.puzzle = room.puzzle  # the puzzle this screen shows; a new game needs a new screen
        self.log_file = log_file

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="top-bar"):
            yield Static(id="current-clue")
            yield Button("Check solution", id="check")
        yield Static(id="result")
        with Horizontal():
            yield CrosswordGrid(self.room.puzzle, self.room.board, self.room.presence)
            with Vertical(id="sidebar"):
                yield ClueList(self.room.puzzle)
                yield PlayerList(self.room)
        yield Footer()

    def on_mount(self) -> None:
        self.room.add_listener(self.show_role)
        self.app.title = self.puzzle.title
        self.show_role()
        grid = self.query_one(CrosswordGrid)
        grid.focus()
        self.show_selection(grid.selected_word)

    def on_unmount(self) -> None:
        self.room.remove_listener(self.show_role)

    def show_role(self) -> None:
        if self.room.puzzle is not self.puzzle or self.room.board is not self.query_one(CrosswordGrid).board:
            self.app.switch_screen(GameScreen(self.room, self.log_file))  # a new game began
            return
        role = "host" if self.room.is_host() else f"host is player {self.room.host_id()}"
        self.app.sub_title = (f"Room {self.room.room_code}, player {self.room.player_id} ({role}), "
                              f"status: {self.room.status()}, log: {self.log_file}")
        if self.room.status() == M.STATUS_COMPLETED:
            self.query_one("#result", Static).update("Puzzle solved! The game is completed.")
            self.query_one("#check", Button).label = "Start new game"

    @on(Button.Pressed, "#check")
    async def check_pressed(self) -> None:
        if self.room.status() == M.STATUS_COMPLETED:
            await self.room.new_game()  # show_role() switches to the new game's screen
            return
        if await self.room.check_solution():
            return  # show_role() has announced the completion
        self.query_one("#result", Static).update("Not correct yet, keep going.")
        self.query_one(CrosswordGrid).focus()

    @on(CrosswordGrid.SelectionChanged)
    def selection_changed(self, message: CrosswordGrid.SelectionChanged) -> None:
        self.show_selection(message.word)

    def show_selection(self, word: Entry | None) -> None:
        """Show the selected word's clue above the grid and highlight it in the clue list."""
        clue = Text(f"{word.label}: {word.clue}") if word else Text()
        self.query_one("#current-clue", Static).update(clue)
        self.query_one(ClueList).show(word)


class CrosswordApp(App):
    CSS = """
    #join-form {
        width: 60;
        height: auto;
        margin: 1 2;
    }
    #join-form Input {
        margin-bottom: 1;
    }
    #join-buttons {
        height: auto;
    }
    #join-buttons Button {
        margin-right: 2;
    }
    #status {
        margin-top: 1;
    }
    #top-bar {
        height: auto;
    }
    #result {
        margin: 0 2;
    }
    #current-clue {
        width: 1fr;
        margin: 1 2 0 2;
        text-style: bold;
    }
    CrosswordGrid {
        margin: 1 2;
    }
    ClueList {
        width: 1fr;
        margin: 1 2;
    }
    PlayerList {
        margin: 0 2;
    }
    """

    BINDINGS = [Binding("ctrl+q", "quit", "Quit", priority=True)]

    def __init__(self, puzzle: Puzzle, open_room) -> None:
        super().__init__()
        self.puzzle = puzzle
        self.open_room = open_room  # async (address, server_address, name) -> Room
        self.room: Room | None = None

    def on_mount(self) -> None:
        self.title = self.puzzle.title
        self.push_screen(JoinScreen())
