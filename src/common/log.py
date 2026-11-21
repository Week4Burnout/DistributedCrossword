import logging
from pathlib import Path

LOG_FOLDER = Path("logs")


def start_logging(name: str) -> Path:
    """Log this node's events to logs/<name>.log, e.g. logs/127.0.0.2.log."""
    LOG_FOLDER.mkdir(exist_ok=True)
    path = LOG_FOLDER / f"{name}.log"
    logging.basicConfig(
        filename=path,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,
    )
    logging.getLogger("websockets").setLevel(logging.WARNING)
    return path
