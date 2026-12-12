"""
The room manager. The prototype runs a single one; the full design has several behind
a load balancer.

    uv run python -m src.server.main [address]      # default SERVER_IP from src/config.py, port 9000
"""

import asyncio
import sys

from src.common.log import start_logging
from src.common.transport import SERVER_PORT, Transport, parse_address, show
from src.config import SERVER_IP
from src.server.dashboard import CLEAR_SCREEN, render_rooms
from src.server.room_manager import RoomManager

DASHBOARD_INTERVAL = 2  # seconds between terminal redraws


async def run(address) -> None:
    transport = Transport(address)
    manager = RoomManager(transport)
    manager.register_handlers()
    await transport.start()
    await _show_dashboard(manager, address)  # serve until interrupted


async def _show_dashboard(manager, address) -> None:
    """Redraw the room table every DASHBOARD_INTERVAL seconds. Never returns."""
    while True:
        print(CLEAR_SCREEN + render_rooms(manager.registry, address), flush=True)
        await asyncio.sleep(DASHBOARD_INTERVAL)


def main() -> None:
    address = parse_address(sys.argv[1] if len(sys.argv) > 1 else SERVER_IP, SERVER_PORT)
    log_file = start_logging("server", address)
    print(f"room manager on {show(address)}, log: {log_file}")
    try:
        asyncio.run(run(address))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
