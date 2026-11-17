"""
Bully election of the room host. Highest player_id (string comparison) wins.

Handles: ELECTION, ANSWER, COORDINATOR.
"""

ANSWER_TIMEOUT = 2.0        # seconds to wait for ANSWER before declaring victory
COORDINATOR_TIMEOUT = 4.0   # seconds to wait for COORDINATOR after an ANSWER


class BullyElection:
    def __init__(self, node, room):
        self.node = node
        self.room = room

    def register_handlers(self):
        raise NotImplementedError

    async def start_election(self):
        """Send ELECTION to all peers with a higher id; win if nobody answers."""
        raise NotImplementedError

    async def on_election(self, msg):
        """Reply ANSWER and start our own election."""
        raise NotImplementedError

    async def on_answer(self, msg):
        """Someone higher is alive: wait for their COORDINATOR."""
        raise NotImplementedError

    async def on_coordinator(self, msg):
        """Accept the new host: await room.set_host(...)."""
        raise NotImplementedError
