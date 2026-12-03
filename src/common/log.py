import logging
from pathlib import Path

LOG_FOLDER = Path("logs")


def start_logging(role: str, address: tuple[str, int]) -> Path:
    """Log this node's events to logs/<role>-<ip>_<port>.log,
    e.g. logs/player-127.0.0.2_8765.log or logs/server-127.0.0.1_9000.log."""
    LOG_FOLDER.mkdir(exist_ok=True)
    path = LOG_FOLDER / f"{role}-{address[0]}_{address[1]}.log"
    logging.basicConfig(
        filename=path,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,
    )
    logging.getLogger("websockets").setLevel(logging.WARNING)
    return path
