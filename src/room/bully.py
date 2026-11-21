"""
Bully election of the room host. The lowest player_id wins: ids are handed out in
join order, so the player who has been in the room longest takes over.

Started by Room.on_host_lost. Handles: ELECTION, ANSWER, COORDINATOR.
"""

import asyncio
import logging

from src.common import messages as M

ANSWER_TIMEOUT = 3.0        # seconds to wait for a lower id to answer
COORDINATOR_TIMEOUT = 6.0   # seconds to wait for the lower id that answered to take over

log = logging.getLogger("room.bully")


class BullyElection:
    def __init__(self, node, room):
        self.node = node
        self.room = room
        self._election = None
        self._answered = asyncio.Event()

    def register_handlers(self):
        self.node.register_handler(M.ELECTION, self.on_election)
        self.node.register_handler(M.ANSWER, self.on_answer)
        self.node.register_handler(M.COORDINATOR, self.on_coordinator)

    def start_election(self):
        """Start an election in the background, unless one is already running."""
        if self._election is None or self._election.done():
            self._election = asyncio.get_running_loop().create_task(self._run())

    async def _run(self):
        """Ask every lower id whether it is alive. If none answers, become the host;
        if one does, wait for it to announce itself as host."""
        me = self.room.player_id
        while self.room.in_room:
            lower = sorted(pid for pid in self.room.peers() if pid < me)
            log.info("[%s] election: asking players %s", me, lower)
            self._answered.clear()
            for pid in lower:
                await self._send(pid, M.ELECTION)
            if not lower or not await _wait(self._answered, ANSWER_TIMEOUT):
                await self._win()
                return
            await asyncio.sleep(COORDINATOR_TIMEOUT)  # cancelled when a COORDINATOR arrives
            log.info("[%s] election: nobody took over, starting again", me)

    async def on_election(self, msg, reply):
        """A higher id asked: answer, and run our own election in case an even lower id is alive."""
        if self.room.in_room and msg["from"] > self.room.player_id:
            await reply(self._msg(M.ANSWER))
            log.info("[%s] election: answered %s", self.room.player_id, msg["from"])
            self.start_election()

    async def on_answer(self, msg, reply):
        log.info("[%s] election: %s answered", self.room.player_id, msg["from"])
        self._answered.set()

    async def on_coordinator(self, msg, reply):
        if not self.room.in_room:
            return
        host_id = msg["payload"]["host_id"]
        if host_id > self.room.player_id:
            log.info("[%s] %s claims to be host, but this player has a lower id",
                     self.room.player_id, host_id)
            self.start_election()
            return
        if self._election is not None:
            self._election.cancel()
        await self.room.set_host(host_id)

    async def _win(self):
        me = self.room.player_id
        log.info("[%s] election: won, this player is the host", me)
        await self.room.set_host(me)
        for pid in self.room.peers():
            await self._send(pid, M.COORDINATOR, {"host_id": me, "address": list(self.node.address)})

    async def _send(self, player_id, msg_type, payload=None):
        address = self.room.peers().get(player_id)
        if address is not None:
            await self.node.send(address, self._msg(msg_type, payload))

    def _msg(self, msg_type, payload=None):
        return M.make_msg(msg_type, self.room.player_id, payload, room_code=self.room.room_code)


async def _wait(event, timeout):
    """Wait for `event`; False if `timeout` seconds pass first."""
    try:
        await asyncio.wait_for(event.wait(), timeout)
        return True
    except TimeoutError:
        return False
