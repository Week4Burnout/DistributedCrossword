"""In-memory stand-ins for the network and the grid, shared by everybody's tests.

* ``FakeNode`` has the node API membership.py expects: ``address``,
  ``register_handler(type, async fn(msg, reply))`` and ``send(address, msg)``.
* ``await network.settle()`` delivers queued messages in order until nothing is left.
  Every message goes through encode/decode, so anything that would break on the real
  wire breaks here too.
* ``network.crash(address)`` drops all messages to and from that node.
* ``FakeGrid`` is a tiny last-writer-wins grid with the API membership.py uses.
"""
import asyncio
from collections import deque

from src.common import messages as M


def addr(value):
    return (value[0], int(value[1]))


class FakeGrid:
    def __init__(self, player_id):
        self.player_id = player_id
        self.lamport = 0
        self.cells = {}                        # "row,col" -> [letter, lamport, player_id]

    def local_edit(self, row, col, letter):
        self.lamport += 1
        update = {"row": row, "col": col, "letter": letter,
                  "lamport": self.lamport, "player_id": self.player_id}
        self.apply_update(**update)
        return update

    def apply_update(self, row, col, letter, lamport, player_id):
        self.lamport = max(self.lamport, lamport)
        key = f"{row},{col}"
        current = self.cells.get(key)
        if current is None or (lamport, player_id) > (current[1], current[2]):
            self.cells[key] = [letter, lamport, player_id]

    def snapshot(self):
        return {key: list(value) for key, value in self.cells.items()}

    def load_snapshot(self, snapshot):
        for key, (letter, lamport, player_id) in snapshot.items():
            row, col = map(int, key.split(","))
            self.apply_update(row, col, letter, lamport, player_id)

    def letters(self):
        return {key: value[0] for key, value in self.cells.items()}


class FakeNode:
    def __init__(self, network, address):
        self.network = network
        self.address = addr(address)
        self.handlers = {}

    def register_handler(self, msg_type, handler):
        self.handlers[msg_type] = handler

    def send(self, to, msg):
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