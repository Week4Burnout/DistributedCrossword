"""In-memory stand-ins for the network and the puzzle, shared by everybody's tests.

* ``FakeNode`` has the node API membership.py expects: ``address``,
  ``register_handler(type, async fn(msg, reply))``, ``add_disconnect_listener(fn)``
  and ``send(address, msg)`` (the real transport is src/common/transport.py).
* ``await network.settle()`` delivers queued messages in order until nothing is left.
  Every message goes through encode/decode, so anything that would break on the real
  wire breaks here too.
* ``network.crash(address)`` drops all messages to and from that node.
* ``OpenPuzzle`` is a puzzle whose every cell is a white square, so a test can write
  to any (row, col) without depending on a particular puzzle layout.
"""
import asyncio
from collections import deque

from src.common import messages as M


def addr(value):
    return (value[0], int(value[1]))


class OpenPuzzle:
    """Every cell is open, so Board accepts a write to any (row, col)."""

    def is_open(self, cell):
        return True


class FakeNode:
    def __init__(self, network, address):
        self.network = network
        self.address = addr(address)
        self.handlers = {}
        self.disconnect_listeners = []

    def register_handler(self, msg_type, handler):
        self.handlers[msg_type] = handler

    def add_disconnect_listener(self, listener):
        self.disconnect_listeners.append(listener)

    async def send(self, to, msg):
        self.network.enqueue(self.address, addr(to), msg)


class FakeNetwork:
    def __init__(self):
        self.nodes = {}
        self.queue = deque()
        self.log = []                          # (src, dst, type) of delivered messages
        self.crashed = set()

    def add_node(self, address):
        node = FakeNode(self, address)
        self.nodes[node.address] = node
        return node

    def crash(self, address):
        self.crashed.add(addr(address))

    def enqueue(self, src, dst, msg):
        self.queue.append((src, dst, M.decode(M.encode(msg))))

    async def settle(self):
        """Deliver everything, giving waiting coroutines a chance to run in between."""
        quiet = 0
        while quiet < 5:
            if not self.queue:
                quiet += 1
                await asyncio.sleep(0)
                continue
            quiet = 0
            src, dst, msg = self.queue.popleft()
            if src in self.crashed or dst in self.crashed or dst not in self.nodes:
                continue
            self.log.append((src, dst, msg["type"]))
            node = self.nodes[dst]
            handler = node.handlers.get(msg["type"])
            if handler is not None:
                async def reply(answer, _src=src, _node=node):
                    self.enqueue(_node.address, _src, answer)
                await handler(msg, reply)