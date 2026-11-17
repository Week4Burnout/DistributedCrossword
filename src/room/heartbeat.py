"""
Failure detection between players in a room.

Every player broadcasts HEARTBEAT every INTERVAL seconds. A peer that has not
been heard from for TIMEOUT seconds is considered failed: room.on_peer_left(id).

Handles: HEARTBEAT (any received message also counts as a sign of life).
"""

INTERVAL = 1.0
TIMEOUT = 3.0


class HeartbeatMonitor:
    def __init__(self, node, room):
        self.node = node
        self.room = room

    def register_handlers(self):
        raise NotImplementedError

    def start(self):
        """Start sending heartbeats and checking timeouts (uses node.every)."""
        raise NotImplementedError

    def stop(self):
        raise NotImplementedError

    async def on_heartbeat(self, msg):
        """Record that msg["from"] is alive."""
        raise NotImplementedError

    async def check_timeouts(self):
        """Call room.on_peer_left(id) for every peer silent longer than TIMEOUT."""
        raise NotImplementedError
