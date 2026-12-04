"""The room finder: LIST_ROOMS -> ROOM_LIST, the server's public rooms.

The tests using Lobby run on the in-memory network like test_membership. The last ones
use real websockets on 127.0.0.1, because list_rooms() opens its own one-off connection.
"""
import asyncio
import socket

import pytest

from src.common import messages as M
from src.common.transport import Transport
from src.room.membership import Room, RoomError, list_rooms
from src.server.room_manager import RoomManager
from tests.fakes import FakeNetwork, OpenPuzzle

SERVER = ("10.0.0.100", 9000)


class Lobby:
    """A server and players on the in-memory network, and a way to ask for the room list."""

    def __init__(self, host_lost_grace=0.2):
        self.net = FakeNetwork()
        self.server = self.net.add_node(SERVER)
        RoomManager(self.server, host_lost_grace=host_lost_grace).register_handlers()
        self.next_ip = 1

    def player(self, name):
        room = Room(self.net.add_node((f"10.0.0.{self.next_ip}", 7000)), OpenPuzzle(), SERVER,
                    name=name, timeout=0.05)
        self.next_ip += 1
        room.register_handlers()
        return room

    async def run(self, coro):
        task = asyncio.ensure_future(coro)
        await self.net.settle()
        return await task

    async def room_list(self):
        browser = self.net.add_node(("10.0.0.50", 7000))
        replies = []

        async def on_room_list(msg, reply):
            replies.append(msg["payload"]["rooms"])

        browser.register_handler(M.ROOM_LIST, on_room_list)
        await browser.send(SERVER, M.make_msg(M.LIST_ROOMS, None))
        await self.net.settle()
        return replies[0]

    async def server_loses(self, room):
        """`room`'s player crashes and the server's connection to it is gone. Returns a
        future for the server's reaction, which waits out the grace period."""
        self.net.crash(room.node.address)
        reactions = [asyncio.ensure_future(listener(room.node.address))
                     for listener in self.server.disconnect_listeners]
        await asyncio.sleep(0)                 # the server notices before anything else
        return asyncio.gather(*reactions)


async def test_room_list_shows_public_rooms_with_their_player_count():
    lobby = Lobby()
    alice, bob, carol = lobby.player("alice"), lobby.player("bob"), lobby.player("carol")
    public = await lobby.run(alice.create(capacity=4))
    await lobby.run(bob.create(capacity=4, public=False))
    await lobby.run(carol.join(public))
    assert await lobby.room_list() == [{"room_code": public, "player_count": 2, "capacity": 4,
                                        "status": M.STATUS_WAITING}]


async def test_an_ongoing_game_is_listed_and_can_be_joined_from_the_list():
    lobby = Lobby()
    alice, bob = lobby.player("alice"), lobby.player("bob")
    code = await lobby.run(alice.create(capacity=4))
    await lobby.run(alice.start_game("p1"))
    [listed] = await lobby.room_list()
    assert (listed["room_code"], listed["status"]) == (code, M.STATUS_ONGOING)
    await lobby.run(bob.join(listed["room_code"]))
    assert bob.in_room and bob.status() == M.STATUS_ONGOING and bob.puzzle_id == "p1"
    assert (await lobby.room_list())[0]["player_count"] == 2


async def test_a_room_whose_players_all_crashed_disappears_from_the_list():
    lobby = Lobby()
    alice, bob = lobby.player("alice"), lobby.player("bob")
    code = await lobby.run(alice.create(capacity=4))
    await lobby.run(bob.join(code))
    bob_gone = await lobby.server_loses(bob)            # not the host: nothing to wait for
    alice_gone = await lobby.server_loses(alice)
    assert len(await lobby.room_list()) == 1            # still listed during the grace period
    await asyncio.gather(bob_gone, alice_gone)
    assert await lobby.room_list() == []


async def test_a_room_whose_host_crashed_stays_listed_when_a_new_host_registers():
    lobby = Lobby()
    alice, bob = lobby.player("alice"), lobby.player("bob")
    code = await lobby.run(alice.create(capacity=4))
    await lobby.run(bob.join(code))
    alice_gone = await lobby.server_loses(alice)
    await lobby.run(bob.on_peer_left(alice.player_id))  # bob notices too, and takes over
    await lobby.run(bob.set_host(bob.player_id))        # (the election's result)
    await alice_gone
    assert await lobby.room_list() == [{"room_code": code, "player_count": 1, "capacity": 4,
                                        "status": M.STATUS_WAITING}]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
async def server():
    transport = Transport(("127.0.0.1", free_port()))
    manager = RoomManager(transport)
    manager.register_handlers()
    lost = []

    async def on_lost(address):
        lost.append(address)

    transport.add_disconnect_listener(on_lost)
    await transport.start()
    yield transport, manager, lost
    await transport.stop()


async def test_list_rooms_over_a_one_off_connection(server):
    transport, manager, lost = server
    record, _ = manager.registry.create(0, ["127.0.0.2", 8765], 8)
    manager.registry.create(0, ["127.0.0.3", 8765], 8, public=False)
    rooms = await list_rooms(transport.address)
    assert rooms == [{"room_code": record.room_code, "player_count": 1, "capacity": 8,
                      "status": M.STATUS_WAITING}]
    await asyncio.sleep(0.05)              # let the server see the connection close
    assert lost == []                      # a browsing player is not a node that left


async def test_list_rooms_without_a_server_is_a_timeout():
    with pytest.raises(RoomError, match=M.REASON_TIMEOUT):
        await list_rooms(("127.0.0.1", free_port()))
