"""
A single room manager, without Raft: a stopgap so the client can be run end to end.

    uv run python -m src.server.main [address]      # default SERVER_IP from src/config.py, port 9000
"""

import asyncio
import sys

from src.common.log import start_logging
from src.common.transport import SERVER_PORT, Transport, parse_address, show
from src.config import SERVER_IP
from src.server.room_manager import RoomManager


async def run(address) -> None:
    transport = Transport(address)
    RoomManager(transport).register_handlers()
    await transport.start()
    await asyncio.Future()  # serve until interrupted


def main() -> None:
    address = parse_address(sys.argv[1] if len(sys.argv) > 1 else SERVER_IP, SERVER_PORT)
    log_file = start_logging(f"server-{address[0]}")
    print(f"room manager on {show(address)}, log: {log_file}")
    try:
        asyncio.run(run(address))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
