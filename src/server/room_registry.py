"""The server's room table. A plain data structure: no networking.

The table is soft state: each room's host keeps it up to date with REGISTER_HOST and
ROOM_UPDATE, so it is not replicated.
"""
import hashlib
import random
import secrets

from src.common.messages import REASON_ROOM_FULL, REASON_ROOM_NOT_FOUND, STATUS_WAITING

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # no I, O, 0, 1 (easy to read aloud)
CODE_LENGTH = 5


def hash_key(room_key):
    return hashlib.sha256(room_key.encode()).hexdigest()


class RoomRecord:
    def __init__(self, room_code, key_hash, host_id, host_address, capacity, public=True):
        self.room_code = room_code
        self.key_hash = key_hash          # only the hash of the room key is stored
        self.host_id = host_id
        self.host_address = host_address
        self.epoch = 1                    # +1 on every host change
        self.capacity = capacity
        self.public = public              # listed in the room finder
        self.players = [host_id]
        self.status = STATUS_WAITING
        self.host_lost = None             # set by RoomRegistry.host_lost, cleared when heard from


class RoomRegistry:
    def __init__(self, rng=None):
        self.rooms = {}                   # room_code -> RoomRecord
        self._rng = rng or random.Random()
        self._losses = 0                  # numbers the host_lost marks

    def create(self, host_id, host_address, capacity, public=True):
        """Make a room with a unique code. Returns (record, room_key).

        A private room (public=False) can be joined by its code but isn't listed.
        """
        code = self._new_code()
        room_key = secrets.token_hex(16)
        self.rooms[code] = RoomRecord(code, hash_key(room_key), host_id, host_address,
                                      capacity, public)
        return self.rooms[code], room_key

    def public_rooms(self):
        """The rooms listed in the room finder, oldest first."""
        return [record for record in self.rooms.values() if record.public]

    def find_for_join(self, room_code, player_id=None):
        """Return the room, or raise LookupError(reason) if it can't be joined."""
        record = self.rooms.get(room_code.strip().upper())
        if record is None:
            raise LookupError(REASON_ROOM_NOT_FOUND)
        if player_id not in record.players and len(record.players) >= record.capacity:
            raise LookupError(REASON_ROOM_FULL)
        return record

    def update(self, room_code, room_key, players, status, epoch):
        """Apply a ROOM_UPDATE from the host.

        Returns False if the key is wrong or `epoch` is not the room's current epoch,
        which is how an update from a host that has since been replaced is ignored.
        An empty player list means everyone left, so the room is deleted.
        """
        record = self._authenticate(room_code, room_key)
        if record is None or epoch != record.epoch:
            return False
        record.host_lost = None
        record.players = list(players)
        record.status = status
        if not players:
            del self.rooms[record.room_code]
        return True

    def register_host(self, room_code, room_key, host_id, host_address):
        """A newly elected host takes over the room. Returns the new epoch, or None."""
        record = self._authenticate(room_code, room_key)
        if record is None:
            return None
        record.host_lost = None
        if record.host_id != host_id:
            record.host_id = host_id
            record.epoch += 1
        record.host_address = host_address
        return record.epoch

    def host_lost(self, address):
        """The server's connection to `address` is gone. Mark the rooms it hosts and
        return [(room_code, mark)] for remove_abandoned. An update or a new host for a
        room clears its mark."""
        self._losses += 1
        lost = []
        for record in self.rooms.values():
            if _same_address(record.host_address, address):
                record.host_lost = self._losses
                lost.append((record.room_code, self._losses))
        return lost

    def remove_abandoned(self, room_code, mark):
        """Delete the room if nothing has been heard from it since host_lost gave it
        `mark`: everyone in it is gone. Returns True if it was deleted."""
        record = self.rooms.get(room_code)
        if record is None or record.host_lost != mark:
            return False
        del self.rooms[room_code]
        return True

    def _authenticate(self, room_code, room_key):
        record = self.rooms.get(room_code)
        if record is None or hash_key(room_key) != record.key_hash:
            return None
        return record

    def _new_code(self):
        while True:
            code = "".join(self._rng.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            if code not in self.rooms:
                return code


def _same_address(a, b):
    """Addresses arrive as lists in messages and as tuples from the transport."""
    return (str(a[0]), int(a[1])) == (str(b[0]), int(b[1]))