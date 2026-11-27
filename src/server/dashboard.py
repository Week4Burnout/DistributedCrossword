"""Render a live room table for the server terminal.

A demo aid: the server prints a snapshot of its room registry so you can see, while
it runs, which rooms exist and whether each is waiting / ongoing / completed, who the
host is, and how many host changes it has had (epoch). Pure formatting — it reads the
registry, it never changes it.
"""
from datetime import datetime

from src.common.transport import show

HEADERS = ("Room", "Status", "Players", "Host", "Epoch")
CLEAR_SCREEN = "\033[2J\033[H"  # ANSI: clear the screen and move the cursor home


def _host(record) -> str:
    addr = record.host_address
    # address travels as a JSON [ip, port] list, so it arrives as a list (or a tuple).
    shown = show(addr) if isinstance(addr, (list, tuple)) and len(addr) == 2 else str(addr)
    return f"{record.host_id} @{shown}"


def _rows(registry) -> list[tuple[str, ...]]:
    return [
        (record.room_code,
         record.status,
         f"{len(record.players)} / {record.capacity}",
         _host(record),
         str(record.epoch))
        for record in registry.rooms.values()
    ]


def render_rooms(registry, address) -> str:
    """Return the room table as one printable string (no screen clearing)."""
    rows = _rows(registry) or [("(none)", "-", "-", "-", "-")]
    widths = [len(h) for h in HEADERS]
    for row in rows:
        widths = [max(w, len(cell)) for w, cell in zip(widths, row)]

    def border(left, mid, right) -> str:
        return left + mid.join("─" * (w + 2) for w in widths) + right

    def line(cells) -> str:
        return "│ " + " │ ".join(c.ljust(w) for c, w in zip(cells, widths)) + " │"

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    players = sum(len(r.players) for r in registry.rooms.values())
    body = [
        f"room manager on {show(address)}        {now}",
        border("┌", "┬", "┐"),
        line(HEADERS),
        border("├", "┼", "┤"),
        *(line(row) for row in rows),
        border("└", "┴", "┘"),
        f"{len(registry.rooms)} rooms · {players} players",
    ]
    return "\n".join(body)
