"""Bully election of the room host (src/room/bully.py).

Real Rooms, real BullyElections and the real server on the in-memory network, wired
like src/room/main.py. The election's timeouts are shortened; until() keeps the network
running while an election waits for an answer that may never come.
"""
import asyncio

import pytest

from src.common import messages as M
from src.room import bully
from src.room.bully import BullyElection
from src.room.membership import Room
from src.server.room_manager import RoomManager
from tests.fakes import FakeNetwork, OpenPuzzle

SERVER = ("10.0.0.100", 9000)


@pytest.fixture(autouse=True)
def short_timeouts(monkeypatch):
    monkeypatch.setattr(bully, "ANSWER_TIMEOUT", 0.05)
    monkeypatch.setattr(bully, "COORDINATOR_TIMEOUT", 0.1)


class Cluster:
    def __init__(self):
        self.net = FakeNetwork()
        self.server = RoomManager(self.net.add_node(SERVER))
        self.server.register_handlers()
        self.players = []

    def player(self, name):
        node = self.net.add_node((f"10.0.0.{len(self.players) + 1}", 7000))
        room = Room(node, OpenPuzzle(), SERVER, name=name, timeout=0.05)
        room.bully = BullyElection(node, room)
        room.register_handlers()
        room.bully.register_handlers()
        room.on_host_lost = room.bully.start_election
        self.players.append(room)
        return room

    async def run(self, coro):
        task = asyncio.ensure_future(coro)
        await self.net.settle()
        return await task

    async def until(self, condition, timeout=2.0):
        """Deliver messages, letting the election's timeouts run, until condition() holds."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not condition():
            assert loop.time() < deadline, "the election did not finish"
            await self.net.settle()
            await asyncio.sleep(0.01)

    def crash(self, player, noticed_by=None):
        """`player` stops. The players in `noticed_by` (default: all still running) see
        the connection to it drop, as their transports report after a ping timeout; the
        others still count it as a peer."""
        self.net.crash(player.node.address)
        if noticed_by is None:
            noticed_by = [p for p in self.players if p.node.address not in self.net.crashed]
        for other in noticed_by:
            for listener in other.node.disconnect_listeners:
                asyncio.ensure_future(listener(player.node.address))


def hosts(*players):
    return [player.host_id() for player in players]


def letters(room):
    return {change.cell: change.letter for change in room.board.snapshot()}


@pytest.fixture
async def room():
    """alice (host, id 0), bob (1), carol (2) and dave (3) in one room."""
    c = Cluster()
    players = [c.player(name) for name in ("alice", "bob", "carol", "dave")]
    code = await c.run(players[0].create(capacity=4))
    for player in players[1:]:
        await c.run(player.join(code))
    return c, code, *players


async def test_when_the_host_leaves_the_lowest_remaining_id_takes_over(room):
    c, code, alice, bob, carol, dave = room
    c.net.log.clear()
    await c.run(alice.leave())
    await c.until(lambda: hosts(bob, carol, dave) == [1, 1, 1])
    assert bob.is_host()
    record = c.server.registry.rooms[code]
    assert (record.host_id, record.host_address, record.epoch) == (1, list(bob.node.address), 2)

    ids = {p.node.address: p.player_id for p in (bob, carol, dave)}
    sent = {(ids[src], ids[dst], kind) for src, dst, kind in c.net.log
            if kind in (M.ELECTION, M.ANSWER, M.COORDINATOR)}
    assert all(dst < src for src, dst, kind in sent if kind == M.ELECTION)  # only lower ids
    assert {(2, 1, M.ELECTION), (3, 1, M.ELECTION), (3, 2, M.ELECTION),
            (1, 2, M.ANSWER), (1, 2, M.COORDINATOR), (1, 3, M.COORDINATOR)} <= sent


async def test_a_crashed_host_is_replaced_and_the_board_carries_on(room):
    c, code, alice, bob, carol, dave = room
    alice.board.write((0, 0), "A")
    await c.net.settle()
    c.crash(alice)
    await c.until(lambda: hosts(bob, carol, dave) == [1, 1, 1])
    assert set(bob.peers()) == {2, 3} and c.server.registry.rooms[code].host_id == 1
    carol.board.write((0, 1), "C")
    await c.net.settle()
    assert letters(bob) == letters(carol) == letters(dave) == {(0, 0): "A", (0, 1): "C"}


async def test_a_lower_id_that_crashed_unnoticed_does_not_block_the_election(room):
    c, code, alice, bob, carol, dave = room
    c.crash(bob, noticed_by=[])             # carol and dave still count bob as a peer
    c.crash(alice)
    await c.until(lambda: hosts(carol, dave) == [2, 2])   # bob never answered carol
    assert c.server.registry.rooms[code].host_id == 2


async def test_if_the_lower_id_that_answered_never_takes_over_the_election_restarts(room):
    c, code, alice, bob, carol, dave = room

    async def crash_instead_of_taking_over():
        c.net.crash(bob.node.address)

    bob.bully._win = crash_instead_of_taking_over
    c.crash(alice, noticed_by=[carol, dave])  # bob still waits for alice, so he answers
    await c.until(lambda: hosts(carol, dave) == [2, 2])   # carol asked again, then won
    assert c.server.registry.rooms[code].host_id == 2


async def test_a_host_claim_from_a_higher_id_is_challenged(room):
    c, code, alice, bob, carol, dave = room
    await c.run(alice.leave())
    await c.until(lambda: hosts(bob, carol, dave) == [1, 1, 1])
    c.net.log.clear()
    claim = M.make_msg(M.COORDINATOR, 3, {"host_id": 3, "address": list(dave.node.address)},
                       room_code=code)
    for player in (bob, carol):
        await dave.node.send(player.node.address, claim)
    await c.net.settle()
    assert hosts(bob, carol, dave) == [1, 1, 1]
    assert (bob.node.address, dave.node.address, M.COORDINATOR) in c.net.log  # bob re-announced
