"""Server-side message handlers. Each one reads a message, calls the registry, replies.

Wiring (server/main.py):
    manager = RoomManager(node)
    manager.register_handlers()

Handlers are ``async def handler(msg, reply)``; ``await reply(msg)`` answers over the
connection the request arrived on, so the server never opens a connection itself.
"""
import asyncio
import logging

from src.common import messages as M
from src.server.room_registry import RoomRegistry

log = logging.getLogger("server.room_manager")

DEFAULT_CAPACITY = 3
# Seconds a room whose host's connection is lost waits for a new host to register.
# The other players notice the crash within the ping timeout (8 s) and elect one in
# a few seconds more, so 30 s leaves a good margin.
HOST_LOST_GRACE = 30


class RoomManager:
    def __init__(self, node, registry=None, host_lost_grace=HOST_LOST_GRACE):
        self.node = node
        self.registry = registry or RoomRegistry()
        self.host_lost_grace = host_lost_grace

    def register_handlers(self):
        self.node.register_handler(M.CREATE_ROOM, self.on_create_room)
        self.node.register_handler(M.JOIN_ROOM, self.on_join_room)
        self.node.register_handler(M.ROOM_UPDATE, self.on_room_update)
        self.node.register_handler(M.REGISTER_HOST, self.on_register_host)
        self.node.register_handler(M.LIST_ROOMS, self.on_list_rooms)
        self.node.add_disconnect_listener(self.on_disconnect)

    async def on_create_room(self, msg, reply):
        p = msg["payload"]
        record, room_key = self.registry.create(
            p["player_id"], p["address"], p.get("capacity") or DEFAULT_CAPACITY,
            public=bool(p.get("public", True)))
        log.info("room=%s event=created host=%s players=1/%d public=%s",
                 record.room_code, record.host_id, record.capacity, record.public)
        await reply(self._msg(M.CREATE_ROOM_OK, record.room_code, record.epoch,
                              {"room_code": record.room_code, "room_key": room_key,
                               "epoch": record.epoch, "capacity": record.capacity}))

    async def on_join_room(self, msg, reply):
        try:
            record = self.registry.find_for_join(msg["payload"]["room_code"],
                                                 msg["payload"].get("player_id"))
        except LookupError as err:
            reason = err.args[0]
            log.info("join %s rejected: %s", msg["payload"]["room_code"], reason)
            await reply(self._msg(M.JOIN_REJECT, None, None, {"reason": reason}))
            return
        await reply(self._msg(M.JOIN_REDIRECT, record.room_code, record.epoch,
                              {"host_id": record.host_id,
                               "host_address": record.host_address}))

    async def on_room_update(self, msg, reply):
        p = msg["payload"]
        code = msg["room_code"]
        before = self.registry.rooms.get(code)
        old_status = before.status if before else None
        old_count = len(before.players) if before else 0
        if not self.registry.update(code, p["room_key_proof"], p["players"], p["status"],
                                    msg["epoch"]):
            log.warning("ROOM_UPDATE for %s ignored: unknown room, wrong key or stale epoch "
                        "(got %s, current %s)", code, msg["epoch"], before.epoch if before else None)
            return
        after = self.registry.rooms.get(code)  # None if everyone left and the room was deleted
        if after is None:
            log.info("room=%s event=closed", code)
        elif after.status != old_status:
            log.info("room=%s event=status status=%s players=%d/%d",
                     code, after.status, len(after.players), after.capacity)
        elif len(after.players) != old_count:
            log.info("room=%s event=players players=%d/%d",
                     code, len(after.players), after.capacity)
        # No reply: ROOM_UPDATE is one-way.

    async def on_register_host(self, msg, reply):
        p = msg["payload"]
        epoch = self.registry.register_host(msg["room_code"], p["room_key_proof"],
                                            msg["from"], p["address"])
        if epoch is None:
            log.warning("REGISTER_HOST for %s ignored: unknown room or wrong key",
                        msg["room_code"])
            return
        log.info("room=%s event=newhost host=%s epoch=%d", msg["room_code"], msg["from"], epoch)
        await reply(self._msg(M.REGISTER_HOST_OK, msg["room_code"], epoch, {"epoch": epoch}))

    async def on_list_rooms(self, msg, reply):
        # Not logged: the join screen asks every few seconds.
        rooms = [{"room_code": r.room_code, "player_count": len(r.players),
                  "capacity": r.capacity, "status": r.status}
                 for r in self.registry.public_rooms()]
        await reply(self._msg(M.ROOM_LIST, None, None, {"rooms": rooms}))

    async def on_disconnect(self, address):
        """The connection to `address` is gone. If it hosted a room, the other players
        (if any) elect a new host, who registers here. The server only knows the host's
        address, so it waits host_lost_grace seconds: if neither a new host nor an update
        has come by then, everyone in the room is gone and the room is deleted."""
        lost = self.registry.host_lost(address)
        if not lost:
            return
        for code, _ in lost:
            log.info("room=%s event=hostlost wait=%ss", code, self.host_lost_grace)
        await asyncio.sleep(self.host_lost_grace)
        for code, mark in lost:
            if self.registry.remove_abandoned(code, mark):
                log.info("room=%s event=closed reason=abandoned", code)

    @staticmethod
    def _msg(msg_type, room_code, epoch, payload):
        return M.make_msg(msg_type, "server", payload, room_code=room_code, epoch=epoch)