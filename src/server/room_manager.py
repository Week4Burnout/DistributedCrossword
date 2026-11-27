"""Server-side message handlers. Each one reads a message, calls the registry, replies.

Wiring (server/main.py):
    manager = RoomManager(node)
    manager.register_handlers()

Handlers are ``async def handler(msg, reply)``; ``await reply(msg)`` answers over the
connection the request arrived on, so the server never opens a connection itself.
"""
import logging

from src.common import messages as M
from src.server.room_registry import RoomRegistry

log = logging.getLogger("server.room_manager")

DEFAULT_CAPACITY = 3


class RoomManager:
    def __init__(self, node, registry=None):
        self.node = node
        self.registry = registry or RoomRegistry()

    def register_handlers(self):
        self.node.register_handler(M.CREATE_ROOM, self.on_create_room)
        self.node.register_handler(M.JOIN_ROOM, self.on_join_room)
        self.node.register_handler(M.ROOM_UPDATE, self.on_room_update)
        self.node.register_handler(M.REGISTER_HOST, self.on_register_host)
        self.node.register_handler(M.LIST_ROOMS, self.on_list_rooms)

    async def on_create_room(self, msg, reply):
        p = msg["payload"]
        record, room_key = self.registry.create(
            p["player_id"], p["address"], p.get("capacity") or DEFAULT_CAPACITY,
            public=bool(p.get("public", True)))
        log.info("room %s (%s) created by %s", record.room_code,
                 "public" if record.public else "private", record.host_id)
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
        if not self.registry.update(msg["room_code"], p["room_key_proof"],
                                    p["players"], p["status"]):
            log.warning("ROOM_UPDATE for %s ignored: unknown room or wrong key",
                        msg["room_code"])
        # No reply: ROOM_UPDATE is one-way.

    async def on_register_host(self, msg, reply):
        p = msg["payload"]
        epoch = self.registry.register_host(msg["room_code"], p["room_key_proof"],
                                            msg["from"], p["address"])
        if epoch is None:
            log.warning("REGISTER_HOST for %s ignored: unknown room or wrong key",
                        msg["room_code"])
            return
        log.info("room %s: new host %s (epoch %d)", msg["room_code"], msg["from"], epoch)
        await reply(self._msg(M.REGISTER_HOST_OK, msg["room_code"], epoch, {"epoch": epoch}))

    async def on_list_rooms(self, msg, reply):
        # Not logged: the join screen asks every few seconds.
        rooms = [{"room_code": r.room_code, "player_count": len(r.players),
                  "capacity": r.capacity, "status": r.status}
                 for r in self.registry.public_rooms()]
        await reply(self._msg(M.ROOM_LIST, None, None, {"rooms": rooms}))

    @staticmethod
    def _msg(msg_type, room_code, epoch, payload):
        return M.make_msg(msg_type, "server", payload, room_code=room_code, epoch=epoch)