"""
Room membership: create / join / leave, peer list, host, game start and end.

Wiring (done in room/main.py):
    room      = Room(node, player_id, grid, server_address)
    bully     = BullyElection(node, room)
    heartbeat = HeartbeatMonitor(node, room)
    room.on_host_lost = bully.start_election

Handles: JOIN_REQUEST, JOIN_ACCEPT, JOIN_REJECT, PEER_JOINED, HELLO,
         LEAVE_ROOM, START_GAME, PUZZLE_COMPLETED, CELL_UPDATE (passes to grid),
         and the server replies CREATE_ROOM_OK, JOIN_REDIRECT, REGISTER_HOST_OK.
"""


import asyncio
import inspect
import logging
import time

from src.common import messages as M

log = logging.getLogger("room.membership")


class RoomError(Exception):
    """create() or join() failed. ``reason`` is one of the REASON_* constants."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _addr(value):
    """JSON turns (ip, port) into [ip, port]; always store tuples."""
    return (value[0], int(value[1]))


class Room:
    def __init__(self, node, player_id, grid, server_address, timeout=3.0):
        self.node = node
        self.player_id = player_id
        self.grid = grid
        self.server_address = _addr(server_address)
        self.timeout = timeout             # seconds to wait for a reply
        self.on_host_lost = None   # set by main.py: called when the host leaves or times out

        self.in_room = False
        self.room_code = None
        self.room_key = None
        self.puzzle_id = None
        self.capacity = None               # max players; the host enforces it
        self._epoch = None                 # from the server; only the host uses it
        self._host_id = None
        self._status = None
        self._peers = {}                   # player_id -> (ip, port), not including me
        self._pending = None               # future waiting for a server/host reply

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
            M.CELL_UPDATE: self._on_cell_update,
        }
        for msg_type, handler in handlers.items():
            self.node.register_handler(msg_type, handler)

    # --- actions (called by ui / main) ------------------------------------------
    async def create(self, capacity=None):
        """Ask the server for a new room; this player becomes host. Returns room_code."""
        reply = await self._request(self.server_address, M.CREATE_ROOM, {
            "player_id": self.player_id, "address": list(self.node.address),
            "capacity": capacity})
        p = reply["payload"]
        self.room_code, self.room_key, self._epoch = p["room_code"], p["room_key"], p["epoch"]
        self.capacity = p["capacity"]
        self._host_id = self.player_id
        self._status = M.STATUS_WAITING
        self._peers = {}
        self.in_room = True
        log.info("[%s] created room %s", self.player_id, self.room_code)
        return self.room_code

    async def join(self, room_code, room_key=None):
        """JOIN_ROOM to server -> JOIN_REQUEST to host -> HELLO to every peer.

        Pass the room_key you got earlier to rejoin under the same player_id after a
        disconnect; without it, a player_id already in the room is rejected.
        """
        redirect = await self._request(self.server_address, M.JOIN_ROOM,
                                       {"room_code": room_code, "player_id": self.player_id})
        room_code = redirect["room_code"]
        request = {"player_id": self.player_id, "address": list(self.node.address)}
        if room_key:
            request["room_key"] = room_key
        accept = await self._request(_addr(redirect["payload"]["host_address"]),
                                     M.JOIN_REQUEST, request, room_code=room_code)
        p = accept["payload"]
        self.room_code, self.room_key, self.capacity = room_code, p["room_key"], p["capacity"]
        self._host_id, self._status, self.puzzle_id = p["host_id"], p["status"], p["puzzle"]
        self._peers = {peer["player_id"]: _addr(peer["address"]) for peer in p["peers"]}
        self._peers[p["host_id"]] = _addr(redirect["payload"]["host_address"])
        self.grid.load_snapshot(p["grid_snapshot"])
        self.in_room = True
        for peer_id, address in self._peers.items():
            if peer_id != self._host_id:            # the host already knows us
                await self._send(address, M.HELLO, {"address": list(self.node.address)})
        log.info("[%s] joined room %s", self.player_id, self.room_code)

    async def start_game(self, puzzle_id):
        """Host only: broadcast START_GAME and send ROOM_UPDATE to the server."""
        if not self.is_host():
            raise RoomError("not_host")
        if self._status == M.STATUS_ONGOING:
            raise RoomError("already_started")
        self._status, self.puzzle_id = M.STATUS_ONGOING, puzzle_id
        await self._broadcast(M.START_GAME, {"puzzle_id": puzzle_id, "start_time": time.time()})
        await self._send_room_update()

    async def edit(self, row, col, letter):
        """Local edit: grid.local_edit() then broadcast CELL_UPDATE."""
        update = self.grid.local_edit(row, col, letter)
        await self._broadcast(M.CELL_UPDATE, {
            k: update[k] for k in ("row", "col", "letter", "lamport", "player_id")})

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

    # --- state (used by bully, heartbeat, ui) ------------------------------------
    def peers(self):
        """{player_id: address} of the other players in the room."""
        return dict(self._peers)

    def host_id(self):
        return self._host_id

    def is_host(self):
        return self.in_room and self._host_id == self.player_id

    def status(self):
        """One of the STATUS_* values in src/common/messages.py."""
        return self._status

    async def set_host(self, new_host_id):
        """
        Called by bully on COORDINATOR. If new_host_id is this player,
        send REGISTER_HOST to the server.
        """
        self._host_id = new_host_id
        if new_host_id == self.player_id:
            await self._send(self.server_address, M.REGISTER_HOST,
                             {"room_key_proof": self.room_key,
                              "address": list(self.node.address)})

    async def on_peer_left(self, peer_id):
        """
        Called on LEAVE_ROOM or by heartbeat timeout. Removes the peer;
        if it was the host, calls self.on_host_lost().
        """
        if self._peers.pop(peer_id, None) is None:
            return                                   # unknown, or already removed
        log.info("[%s] %s left", self.player_id, peer_id)
        if peer_id == self._host_id:
            if self.on_host_lost is not None:
                result = self.on_host_lost()
                if inspect.isawaitable(result):
                    await result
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
        player_id, address = p["player_id"], _addr(p["address"])
        known = self._peers.get(player_id)
        if player_id == self.player_id:
            known = self.node.address

        if known is not None and known != address:
            if p.get("room_key") != self.room_key or player_id == self.player_id:
                await reply(self._msg(M.JOIN_REJECT,
                                      {"reason": M.REASON_DUPLICATE_PLAYER_ID}))
                return
            log.info("[%s] %s rejoined", self.player_id, player_id)   # new address
        elif known is None and 1 + len(self._peers) >= self.capacity:
            # The host handles joins one at a time, so this count is always current:
            # the room can never go over capacity. A rejoin does not add a player.
            await reply(self._msg(M.JOIN_REJECT, {"reason": M.REASON_ROOM_FULL}))
            return
        is_new = known != address
        self._peers[player_id] = address

        await reply(self._msg(M.JOIN_ACCEPT, {
            "room_key": self.room_key, "host_id": self.player_id,
            "peers": [{"player_id": pid, "address": list(a)}
                      for pid, a in self._peers.items() if pid != player_id],
            "puzzle": self.puzzle_id, "grid_snapshot": self.grid.snapshot(),
            "status": self._status, "capacity": self.capacity}))
        if is_new:                                   # not a retry of the same request
            await self._broadcast(M.PEER_JOINED, {"player_id": player_id,
                                                  "address": list(address)},
                                  exclude=player_id)
            await self._send_room_update()

    async def _on_peer_joined(self, msg, reply):
        p = msg["payload"]
        if self.in_room and p["player_id"] != self.player_id:
            self._peers[p["player_id"]] = _addr(p["address"])

    async def _on_hello(self, msg, reply):
        # HELLO may arrive before the host's PEER_JOINED; adding twice is harmless.
        if self.in_room:
            self._peers[msg["from"]] = _addr(msg["payload"]["address"])

    async def _on_leave_room(self, msg, reply):
        await self.on_peer_left(msg["from"])

    async def _on_start_game(self, msg, reply):
        if self.in_room:
            self._status, self.puzzle_id = M.STATUS_ONGOING, msg["payload"]["puzzle_id"]

    async def _on_cell_update(self, msg, reply):
        if self.in_room:
            p = msg["payload"]
            self.grid.apply_update(p["row"], p["col"], p["letter"], p["lamport"],
                                   p["player_id"])

    # --- helpers -----------------------------------------------------------------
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
            players = sorted([self.player_id, *self._peers])
        await self._send(self.server_address, M.ROOM_UPDATE, {
            "players": players, "status": self._status, "room_key_proof": self.room_key},
            epoch=self._epoch)

    def _msg(self, msg_type, payload, room_code=None, epoch=None):
        # lamport stays 0 in the envelope for now; cell order uses the grid's own clock.
        return M.make_msg(msg_type, self.player_id, payload,
                          room_code=room_code or self.room_code, epoch=epoch)

    async def _send(self, address, msg_type, payload, room_code=None, epoch=None):
        result = self.node.send(address, self._msg(msg_type, payload, room_code, epoch))
        if inspect.isawaitable(result):
            await result

    async def _broadcast(self, msg_type, payload, exclude=None):
        for player_id, address in list(self._peers.items()):
            if player_id != exclude:
                await self._send(address, msg_type, payload)