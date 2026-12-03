"""
Room membership: create / join / leave, peer list, host, game start and end.

Wiring (done in room/main.py):
    room      = Room(transport, puzzle, server_address, name)
    bully     = BullyElection(transport, room)
    room.on_host_lost = bully.start_election

Player ids are handed out by the host in join order (the creator is 0) and never
reused; Bully elects the lowest id. A peer is gone when it sends LEAVE_ROOM, or when
the transport loses every connection to it (closed, crashed, or pings timed out).

The Room owns this player's Board (letters) and Presence (who is on which square);
every local write or move is broadcast, and every received one is merged.

Handles: JOIN_REQUEST, JOIN_ACCEPT, JOIN_REJECT, PEER_JOINED, HELLO,
         LEAVE_ROOM, START_GAME, PUZZLE_COMPLETED, CELL_UPDATE, GRID_SNAPSHOT, CURSOR,
         and the server replies CREATE_ROOM_OK, JOIN_REDIRECT, REGISTER_HOST_OK.

list_rooms(server_address) asks the server for its public rooms (the room finder)
before there is a Room.
"""


import asyncio
import logging

from websockets.exceptions import WebSocketException

from src.common import messages as M
from src.common.transport import request
from src.room.crdt import Board, change_from_payload, change_to_payload
from src.room.presence import Presence, position_from_payload, position_to_payload

log = logging.getLogger("room.membership")


class RoomError(Exception):
    """create(), join() or list_rooms() failed. ``reason`` is one of the REASON_* constants."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _addr(value):
    """JSON turns (ip, port) into [ip, port]; always store tuples."""
    return (value[0], int(value[1]))


async def list_rooms(server_address):
    """The server's public rooms, oldest first: a list of
    {"room_code", "player_count", "capacity", "status"}.

    Uses a one-off connection, so the player needs no address of their own yet.
    Raises RoomError(REASON_TIMEOUT) if the server doesn't answer, like join().
    """
    try:
        reply = await request(_addr(server_address), M.make_msg(M.LIST_ROOMS, None))
    except (OSError, TimeoutError, WebSocketException, ValueError):
        raise RoomError(M.REASON_TIMEOUT) from None
    return reply["payload"]["rooms"]                # the server answers with ROOM_LIST


class Room:
    def __init__(self, node, puzzle, server_address, name="", timeout=3.0):
        self.node = node
        self.puzzle = puzzle
        self.server_address = _addr(server_address)
        self.name = name
        self.timeout = timeout             # seconds to wait for a reply
        self.on_host_lost = None   # set by main.py: called when the host leaves or times out
        self.puzzle_ids = lambda: []        # set by main.py: ids of all available puzzles
        self.load_puzzle = None             # set by main.py: puzzle id -> Puzzle

        self.player_id = None              # handed out by the host when joining
        self.board = None                  # Board and Presence exist once the id is known
        self.presence = None
        self.in_room = False
        self.room_code = None
        self.room_key = None
        self.puzzle_id = None
        self.capacity = None               # max players; the host enforces it
        self._epoch = None                 # from the server; only the host uses it
        self._host_id = None
        self._status = None
        self._peers = {}                   # player_id -> (ip, port), not including me
        self._names = {}                   # player_id -> name, including me
        self._highest_id = -1              # the next joiner gets this + 1
        self._joining = False              # waiting for JOIN_ACCEPT
        self._pending = None               # future waiting for a server/host reply
        self._listeners = []
        self._tasks = set()

    def register_handlers(self):
        """Register this module's message handlers on the node."""
        handlers = {
            M.CREATE_ROOM_OK: self._on_reply,
            M.JOIN_REDIRECT: self._on_reply,
            M.JOIN_ACCEPT: self._on_reply,
            M.JOIN_REJECT: self._on_join_reject,
            M.REGISTER_HOST_OK: self._on_register_host_ok,
            M.JOIN_REQUEST: self._on_join_request,
            M.PEER_JOINED: self._on_peer_joined,
            M.HELLO: self._on_hello,
            M.LEAVE_ROOM: self._on_leave_room,
            M.START_GAME: self._on_start_game,
            M.PUZZLE_COMPLETED: self._on_puzzle_completed,
            M.CELL_UPDATE: self._on_cell_update,
            M.GRID_SNAPSHOT: self._on_grid_snapshot,
            M.CURSOR: self._on_cursor,
        }
        for msg_type, handler in handlers.items():
            self.node.register_handler(msg_type, handler)
        self.node.add_disconnect_listener(self._on_disconnect)

    # --- actions (called by ui / main) ------------------------------------------
    async def create(self, capacity=None, public=True):
        """Ask the server for a new room; this player becomes host, as player 0.
        A private room isn't listed in the room finder. Returns room_code."""
        reply = await self._request(self.server_address, M.CREATE_ROOM, {
            "player_id": 0, "address": list(self.node.address), "capacity": capacity,
            "public": public})
        p = reply["payload"]
        self.room_code, self.room_key, self._epoch = p["room_code"], p["room_key"], p["epoch"]
        self.capacity = p["capacity"]
        self._status = M.STATUS_WAITING
        self._peers = {}
        self._enter(player_id=0, host_id=0)
        log.info("[%s] created room %s", self.player_id, self.room_code)
        return self.room_code

    async def join(self, room_code):
        """JOIN_ROOM to server -> JOIN_REQUEST to host -> HELLO to every peer.

        The host hands out the player id. Every join gets a new one, also when a player
        comes back after leaving or crashing.
        """
        self._peers = {}
        redirect = await self._request(self.server_address, M.JOIN_ROOM, {"room_code": room_code})
        room_code = redirect["room_code"]
        self._joining = True               # a peer may say HELLO before JOIN_ACCEPT arrives
        try:
            accept = await self._request(
                _addr(redirect["payload"]["host_address"]), M.JOIN_REQUEST,
                {"address": list(self.node.address), "name": self.name}, room_code=room_code)
        except RoomError:
            self._joining = False
            self._peers = {}
            raise
        p = accept["payload"]
        self.room_code, self.room_key, self.capacity = room_code, p["room_key"], p["capacity"]
        self._status, self.puzzle_id = p["status"], p["puzzle"]
        self._use_puzzle(self.puzzle_id)
        self._enter(p["player_id"], p["host_id"])
        for peer in p["peers"]:
            self._add_peer(peer["player_id"], _addr(peer["address"]), peer["name"])
        self._merge_snapshot(p["grid_snapshot"])
        # The host too: everyone answers HELLO with their board and cursor, which
        # arrive now that we are in the room.
        for address in self.peers().values():
            await self._send(address, M.HELLO, {"address": list(self.node.address), "name": self.name})
        log.info("[%s] joined room %s", self.player_id, self.room_code)

    async def start_game(self, puzzle_id):
        """Host only: broadcast START_GAME and send ROOM_UPDATE to the server."""
        if not self.is_host():
            raise RoomError("not_host")
        if self._status in (M.STATUS_ONGOING, M.STATUS_COMPLETED):
            raise RoomError("already_started")
        self._status, self.puzzle_id = M.STATUS_ONGOING, puzzle_id
        self._changed()
        await self._broadcast(M.START_GAME, {"puzzle_id": puzzle_id})
        await self._send_room_update()

    async def check_solution(self):
        """Compare this player's board with the puzzle's solution.

        Returns True if it is correct. The first correct check completes the game:
        everyone is told with PUZZLE_COMPLETED and the host updates the server.
        """
        if not self.in_room or not self.puzzle.is_solved(self.board.get):
            return False
        if self._status != M.STATUS_COMPLETED:
            self._status = M.STATUS_COMPLETED
            self._changed()
            await self._broadcast(M.PUZZLE_COMPLETED, {"puzzle_id": self.puzzle_id})
            if self.is_host():
                await self._send_room_update()
        return True

    async def new_game(self):
        """Host only, after a completed game: move everyone on to the next puzzle.

        The next puzzle is the one after the current one in id order.
        """
        if not self.is_host():
            raise RoomError("not_host")
        if self._status != M.STATUS_COMPLETED:
            raise RoomError("not_completed")
        ids = sorted(self.puzzle_ids())
        if self.puzzle_id in ids:
            puzzle_id = ids[(ids.index(self.puzzle_id) + 1) % len(ids)]
        else:
            puzzle_id = ids[0] if ids else self.puzzle_id
        self._begin(puzzle_id)
        await self._broadcast(M.START_GAME, {"puzzle_id": puzzle_id})
        await self._send_room_update()

    async def leave(self):
        """Broadcast LEAVE_ROOM (and update the server if host)."""
        if not self.in_room:
            return
        await self._broadcast(M.LEAVE_ROOM, {})
        if self.is_host() and not self._peers:
            # Last player out: an empty player list makes the server delete the room.
            # If others remain, they elect a new host, who updates the server.
            await self._send_room_update(players=[])
        self.in_room = False
        self._peers = {}
        log.info("[%s] left room %s", self.player_id, self.room_code)

    # --- state (used by bully, ui) -----------------------------------------------
    def peers(self):
        """{player_id: address} of the other players in the room."""
        return dict(self._peers)

    def names(self):
        """{player_id: name} of everyone in the room, including me, by id."""
        if not self.in_room:
            return {}
        return {pid: self._names.get(pid, "") for pid in self._player_ids()}

    def host_id(self):
        return self._host_id

    def is_host(self):
        return self.in_room and self._host_id == self.player_id

    def status(self):
        """One of the STATUS_* values in src/common/messages.py."""
        return self._status

    def add_listener(self, listener):
        """Register a function to call whenever someone joins or leaves, the host changes
        or the game's status changes."""
        self._listeners.append(listener)

    def remove_listener(self, listener):
        if listener in self._listeners:
            self._listeners.remove(listener)

    async def set_host(self, new_host_id):
        """
        Called by bully when an election is decided. If new_host_id is this player,
        send REGISTER_HOST to the server.
        """
        self._host_id = new_host_id
        log.info("[%s] player %s is the host", self.player_id, new_host_id)
        self._changed()
        if new_host_id == self.player_id:
            await self._send(self.server_address, M.REGISTER_HOST,
                             {"room_key_proof": self.room_key,
                              "address": list(self.node.address)})

    async def on_peer_left(self, peer_id):
        """
        Called on LEAVE_ROOM or when the connection is lost. Removes the peer;
        if it was the host, calls self.on_host_lost().
        """
        if self._peers.pop(peer_id, None) is None:
            return                                   # unknown, or already removed
        if self.presence is not None:
            self.presence.remove(peer_id)
        log.info("[%s] %s left", self.player_id, peer_id)
        self._changed()
        if peer_id == self._host_id:
            if self.on_host_lost is not None:
                self.on_host_lost()
        elif self.is_host():
            await self._send_room_update()

    # --- handlers ----------------------------------------------------------------
    async def _on_reply(self, msg, reply):
        """CREATE_ROOM_OK, JOIN_REDIRECT, JOIN_ACCEPT: hand the reply to the waiting call."""
        if self._pending is not None and not self._pending.done():
            self._pending.set_result(msg)

    async def _on_join_reject(self, msg, reply):
        if self._pending is not None and not self._pending.done():
            self._pending.set_exception(RoomError(msg["payload"]["reason"]))

    async def _on_register_host_ok(self, msg, reply):
        self._epoch = msg["payload"]["epoch"]
        await self._send_room_update()

    async def _on_join_request(self, msg, reply):
        if not self.is_host():
            return                                   # the joiner's request times out
        p = msg["payload"]
        address = _addr(p["address"])
        # Someone at an address that is already in the room has restarted, or is
        # retrying its join: it replaces its old entry rather than adding a player.
        returning = address in self._peers.values()
        if not returning and 1 + len(self._peers) >= self.capacity:
            # The host handles joins one at a time, so this count is always current:
            # the room can never go over capacity.
            await reply(self._msg(M.JOIN_REJECT, {"reason": M.REASON_ROOM_FULL}))
            return
        # Hand out the id and add the player before the first await, so two players
        # joining at the same moment get different ids. A change made from here on is
        # broadcast to the new player as well as being in the snapshot; merging it twice
        # is harmless.
        player_id = self._highest_id + 1
        self._add_peer(player_id, address, p["name"])
        others = [{"player_id": pid, "address": list(a), "name": self._names.get(pid, "")}
                  for pid, a in [(self.player_id, self.node.address), *self._peers.items()]
                  if pid != player_id]

        await reply(self._msg(M.JOIN_ACCEPT, {
            "player_id": player_id, "room_key": self.room_key, "host_id": self.player_id,
            "peers": others, "puzzle": self.puzzle_id, "grid_snapshot": self._snapshot(),
            "status": self._status, "capacity": self.capacity}))
        log.info("[%s] %s (%s) joined from %s", self.player_id, player_id, p["name"], address)
        await self._broadcast(M.PEER_JOINED, {"player_id": player_id, "address": list(address),
                                              "name": p["name"]},
                              exclude=player_id)
        await self._send_room_update()

    async def _on_peer_joined(self, msg, reply):
        p = msg["payload"]
        if (self.in_room or self._joining) and p["player_id"] != self.player_id:
            self._add_peer(p["player_id"], _addr(p["address"]), p["name"])

    async def _on_hello(self, msg, reply):
        # HELLO may arrive before the host's PEER_JOINED; adding twice is harmless.
        if not (self.in_room or self._joining):
            return
        p = msg["payload"]
        self._add_peer(msg["from"], _addr(p["address"]), p["name"])
        if self.in_room:
            # The snapshot in JOIN_ACCEPT came from the host, which may not have seen
            # our latest changes yet.
            await reply(self._msg(M.GRID_SNAPSHOT, {"grid_snapshot": self._snapshot()}))
            if (mine := self.presence.mine()) is not None:
                await reply(self._msg(M.CURSOR, position_to_payload(mine)))

    async def _on_leave_room(self, msg, reply):
        await self.on_peer_left(msg["from"])

    async def _on_disconnect(self, address):
        for peer_id in [pid for pid, a in self._peers.items() if a == address]:
            await self.on_peer_left(peer_id)

    async def _on_start_game(self, msg, reply):
        if not self.in_room:
            return
        if msg["from"] != self._host_id:
            log.warning("[%s] ignored START_GAME from %s, who is not the host",
                        self.player_id, msg["from"])
            return
        puzzle_id = msg["payload"]["puzzle_id"]
        if self._status == M.STATUS_ONGOING and puzzle_id == self.puzzle_id:
            return                                   # a repeat
        # Coming from the lobby, keep the board: nobody can type there, so its only
        # letters are ones from this game that arrived before START_GAME.
        self._begin(puzzle_id, fresh_board=self._status != M.STATUS_WAITING)

    async def _on_puzzle_completed(self, msg, reply):
        # A PUZZLE_COMPLETED for another puzzle is a late one from the previous game:
        # START_GAME overtook it, and this player is already playing the next puzzle.
        if (self.in_room and msg["payload"]["puzzle_id"] == self.puzzle_id
                and self._status != M.STATUS_COMPLETED):
            self._status = M.STATUS_COMPLETED
            self._changed()
            if self.is_host():
                await self._send_room_update()   # only the host may update the server

    async def _on_cell_update(self, msg, reply):
        if self.in_room:
            change = change_from_payload(msg["payload"])
            try:
                self.board.merge(change)
            except ValueError:
                return                               # a late update from the previous puzzle
            log.info("[%s] received %s from %s", self.player_id, _describe(change), msg["from"])

    async def _on_grid_snapshot(self, msg, reply):
        if self.in_room:
            self._merge_snapshot(msg["payload"]["grid_snapshot"])

    async def _on_cursor(self, msg, reply):
        if not self.in_room:
            return
        position = position_from_payload(msg["payload"])
        if position.player_id != msg["from"]:
            log.warning("[%s] %s tried to move %s's cursor",
                        self.player_id, msg["from"], position.player_id)
            return
        self.presence.merge(position)

    # --- helpers -----------------------------------------------------------------
    def _enter(self, player_id, host_id):
        self.player_id, self._host_id = player_id, host_id
        self._highest_id = max(self._highest_id, player_id)
        self._names[player_id] = self.name
        self._new_board_and_presence()
        self.in_room, self._joining = True, False
        self._changed()

    def _use_puzzle(self, puzzle_id):
        """Switch to the puzzle with this id, if it is another one that we can load."""
        if self.load_puzzle is not None and puzzle_id and puzzle_id != getattr(self.puzzle, "id", None):
            self.puzzle = self.load_puzzle(puzzle_id)

    def _begin(self, puzzle_id, fresh_board=True):
        """Start playing `puzzle_id`, on an empty board if `fresh_board`, and tell the listeners."""
        self._status, self.puzzle_id = M.STATUS_ONGOING, puzzle_id
        self._use_puzzle(puzzle_id)
        if fresh_board:
            self._new_board_and_presence()
        self._changed()

    def _new_board_and_presence(self):
        """Give this player an empty Board and Presence that broadcast its own changes."""
        self.board = Board(self.puzzle, self.player_id)
        self.board.add_local_listener(self._send_change)
        self.presence = Presence(self.player_id)
        self.presence.add_local_listener(self._send_position)

    def _add_peer(self, player_id, address, name):
        for old_id in [pid for pid, a in self._peers.items() if a == address and pid != player_id]:
            del self._peers[old_id]                  # restarted at the same address
            if self.presence is not None:
                self.presence.remove(old_id)
        self._peers[player_id] = address
        self._names[player_id] = name
        self._highest_id = max(self._highest_id, player_id)
        self._changed()

    def _player_ids(self):
        """Ids of everyone in the room, including this player, in ascending order."""
        return sorted([self.player_id, *self._peers])

    def _send_change(self, change):
        log.info("[%s] sent %s", self.player_id, _describe(change))
        self._spawn(self._broadcast(M.CELL_UPDATE, change_to_payload(change)))

    def _send_position(self, position):
        self._spawn(self._broadcast(M.CURSOR, position_to_payload(position)))

    def _snapshot(self):
        return [change_to_payload(change) for change in self.board.snapshot()]

    def _merge_snapshot(self, snapshot):
        for payload in snapshot:
            try:
                self.board.merge(change_from_payload(payload))
            except ValueError:
                pass                                 # not a square of this puzzle

    def _changed(self):
        for listener in list(self._listeners):       # a listener may remove itself
            listener()

    async def _request(self, address, msg_type, payload, room_code=None):
        """Send a message and wait for the reply that a handler passes to _pending."""
        self._pending = asyncio.get_running_loop().create_future()
        try:
            await self._send(address, msg_type, payload, room_code=room_code)
            return await asyncio.wait_for(self._pending, self.timeout)
        except asyncio.TimeoutError:
            raise RoomError(M.REASON_TIMEOUT) from None
        finally:
            self._pending = None

    async def _send_room_update(self, players=None):
        if players is None:
            players = self._player_ids()
        await self._send(self.server_address, M.ROOM_UPDATE, {
            "players": players, "status": self._status, "room_key_proof": self.room_key},
            epoch=self._epoch)

    def _msg(self, msg_type, payload, room_code=None, epoch=None):
        return M.make_msg(msg_type, self.player_id, payload,
                          room_code=room_code or self.room_code, epoch=epoch)

    async def _send(self, address, msg_type, payload, room_code=None, epoch=None):
        await self.node.send(address, self._msg(msg_type, payload, room_code, epoch))

    async def _broadcast(self, msg_type, payload, exclude=None):
        for player_id, address in list(self._peers.items()):
            if player_id != exclude:
                await self._send(address, msg_type, payload)

    def _spawn(self, coroutine):
        """Run `coroutine` in the background. The task is kept in `_tasks` until it finishes."""
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


def _describe(change):
    stamp = change.stamp
    return f"{change.letter or 'erase'!r} at {change.cell} stamp ({stamp.counter}, {stamp.player_id})"
