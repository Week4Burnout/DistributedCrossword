"""
Message contract for the whole system.

Every message is a JSON object with the same envelope:

    {
        "type":      one of the message types below,
        "from":      sender id (a player_id, "server", or None before the host has
                     given the player an id),
        "msg_id":    unique id (uuid4 string), used for logging / de-duplication,
        "lamport":   sender's Lamport clock value when sent,
        "room_code": room the message belongs to (None for messages to/from the server
                     before a room exists),
        "epoch":     room epoch (None when not relevant),
        "payload":   dict with the type-specific fields listed in PAYLOAD_FIELDS
    }

Each message is sent as one websocket text message (src/common/transport.py).
"""

import json
import uuid

# --- Client/host <-> server (src/server/room_manager.py) -------------------
CREATE_ROOM = "CREATE_ROOM"
CREATE_ROOM_OK = "CREATE_ROOM_OK"
JOIN_ROOM = "JOIN_ROOM"
JOIN_REDIRECT = "JOIN_REDIRECT"
JOIN_REJECT = "JOIN_REJECT"            # sent by the server OR by the host
ROOM_UPDATE = "ROOM_UPDATE"
REGISTER_HOST = "REGISTER_HOST"
REGISTER_HOST_OK = "REGISTER_HOST_OK"
LIST_ROOMS = "LIST_ROOMS"              # the room finder: which public rooms are there?
ROOM_LIST = "ROOM_LIST"

# --- Player <-> player: membership (src/room/membership.py) -----------------
JOIN_REQUEST = "JOIN_REQUEST"
JOIN_ACCEPT = "JOIN_ACCEPT"
PEER_JOINED = "PEER_JOINED"
HELLO = "HELLO"
LEAVE_ROOM = "LEAVE_ROOM"
START_GAME = "START_GAME"
PUZZLE_COMPLETED = "PUZZLE_COMPLETED"

# --- Player <-> player: consistency (src/room/crdt.py) ----------------------
CELL_UPDATE = "CELL_UPDATE"
GRID_SNAPSHOT = "GRID_SNAPSHOT"

# --- Player <-> player: where everyone is on the grid (src/room/presence.py) -
CURSOR = "CURSOR"

# --- Player <-> player: host election (src/room/bully.py) -------------------
ELECTION = "ELECTION"
ANSWER = "ANSWER"
COORDINATOR = "COORDINATOR"


# Room status values (used in ROOM_UPDATE, JOIN_ACCEPT)
STATUS_WAITING = "waiting"
STATUS_ONGOING = "ongoing"
STATUS_COMPLETED = "completed"
STATUS_IDLE = "idle"

# Reasons sent in JOIN_REJECT (TIMEOUT is local only: raised when nobody answers)
REASON_ROOM_NOT_FOUND = "room_not_found"
REASON_ROOM_FULL = "room_full"
REASON_TIMEOUT = "timeout"

# Required payload fields per message type.
#   player_id     = int, handed out by the host in join order (the creator is 0)
#   address       = [ip, port]
#   peers         = list of {"player_id": int, "address": [ip, port], "name": str}
#   grid_snapshot = list of CELL_UPDATE payloads, one per cell that has been written
#   rooms         = list of {"room_code": str, "player_count": int, "capacity": int,
#                   "status": str}, one per public room, oldest first
PAYLOAD_FIELDS = {
    # client/host -> server -> client/host
    CREATE_ROOM:      ["player_id", "address"],          # optional: "capacity", "public"
    CREATE_ROOM_OK:   ["room_code", "room_key", "epoch", "capacity"],
    JOIN_ROOM:        ["room_code"],
    JOIN_REDIRECT:    ["host_id", "host_address"],
    JOIN_REJECT:      ["reason"],
    ROOM_UPDATE:      ["players", "status", "room_key_proof"],
    REGISTER_HOST:    ["room_key_proof", "address"],
    REGISTER_HOST_OK: ["epoch"],
    LIST_ROOMS:       [],
    ROOM_LIST:        ["rooms"],

    # membership
    JOIN_REQUEST:     ["address", "name"],
    JOIN_ACCEPT:      ["player_id", "room_key", "host_id", "peers", "puzzle", "grid_snapshot",
                       "status", "capacity"],
    PEER_JOINED:      ["player_id", "address", "name"],
    HELLO:            ["address", "name"],
    LEAVE_ROOM:       [],
    START_GAME:       ["puzzle_id", "start_time"],
    PUZZLE_COMPLETED: ["result"],

    # consistency: last-writer-wins per cell, ordered by (lamport, player_id)
    #   letter "" means the cell was cleared
    CELL_UPDATE:      ["row", "col", "letter", "lamport", "player_id"],
    GRID_SNAPSHOT:    ["grid_snapshot"],                 # reply to HELLO

    # presence: the square a player moved onto, stamped like a CELL_UPDATE
    CURSOR:           ["row", "col", "lamport", "player_id"],

    # bully
    ELECTION:         [],
    ANSWER:           [],
    COORDINATOR:      ["host_id", "address"],
}

ENVELOPE_FIELDS = ["type", "from", "msg_id", "lamport", "room_code", "epoch", "payload"]


def make_msg(msg_type, sender, payload=None, room_code=None, epoch=None, lamport=0):
    """Build a message dict with the envelope above."""
    return {
        "type": msg_type,
        "from": sender,
        "msg_id": str(uuid.uuid4()),
        "lamport": lamport,
        "room_code": room_code,
        "epoch": epoch,
        "payload": dict(payload or {}),
    }


def validate(msg):
    """Raise ValueError if the envelope or the payload fields for msg["type"] are missing."""
    missing = [f for f in ENVELOPE_FIELDS if f not in msg]
    if missing:
        raise ValueError(f"envelope is missing {missing}")
    if msg["type"] not in PAYLOAD_FIELDS:
        raise ValueError(f"unknown message type {msg['type']!r}")
    missing = [f for f in PAYLOAD_FIELDS[msg["type"]] if f not in msg["payload"]]
    if missing:
        raise ValueError(f"{msg['type']} payload is missing {missing}")


def encode(msg):
    """dict -> JSON text."""
    return json.dumps(msg)


def decode(text):
    """JSON text (str or bytes) -> dict. Raises ValueError if it is not a valid message."""
    msg = json.loads(text)          # json.JSONDecodeError is a ValueError
    if not isinstance(msg, dict):
        raise ValueError("a message must be a JSON object")
    validate(msg)
    return msg