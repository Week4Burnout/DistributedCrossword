"""
Node API: the only way the rest of the code sends and receives messages.

Usage:
    node = Node("alice", "127.0.0.1", 6001)
    node.on(CELL_UPDATE, grid_handler)        # async def grid_handler(msg): ...
    await node.start()
    await node.send("bob", msg)
    await node.broadcast(msg)

The Node:
  - stamps "lamport" on every outgoing message (clock.tick())
  - updates the clock on every incoming message (clock.update(msg["lamport"]))
  - logs every SEND / RECV with common.log.log_event
  - calls exactly one handler per incoming message type
"""


class Node:
    def __init__(self, node_id, host, port):
        self.node_id = node_id
        self.host = host
        self.port = port

    # --- lifecycle -----------------------------------------------------------
    async def start(self):
        """Start listening on (host, port)."""
        raise NotImplementedError

    async def stop(self):
        """Close all connections and stop listening."""
        raise NotImplementedError

    # --- handlers --------------------------------------------------------------
    def on(self, msg_type, handler):
        """Register `async def handler(msg)` for a message type (one handler per type)."""
        raise NotImplementedError

    # --- peers -------------------------------------------------------------------
    def add_peer(self, peer_id, address):
        """Remember a peer's address [ip, port]. Connection is opened lazily on first send."""
        raise NotImplementedError

    def remove_peer(self, peer_id):
        """Forget a peer and close its connection."""
        raise NotImplementedError

    def peers(self):
        """Return {peer_id: address} of all known peers."""
        raise NotImplementedError

    # --- sending -----------------------------------------------------------------
    async def send(self, peer_id, msg):
        """Send to a known peer. Returns False (and logs) if the peer is unreachable."""
        raise NotImplementedError

    async def send_to_address(self, address, msg):
        """Send to an address that is not a known peer (e.g. the server, a host before joining)."""
        raise NotImplementedError

    async def broadcast(self, msg):
        """Send to all known peers."""
        raise NotImplementedError

    # --- timers ----------------------------------------------------------------
    def every(self, interval, coro_fn):
        """Run `await coro_fn()` every `interval` seconds until stop(). Returns a cancel handle."""
        raise NotImplementedError

    def after(self, delay, coro_fn):
        """Run `await coro_fn()` once after `delay` seconds. Returns a cancel handle."""
        raise NotImplementedError
