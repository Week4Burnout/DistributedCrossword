"""The room finder: LIST_ROOMS -> ROOM_LIST, the server's public rooms.

The first test runs on the in-memory network like test_membership. The others use real
websockets on 127.0.0.1, because list_rooms() opens its own one-off connection.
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


async def test_room_list_shows_public_rooms_with_their_player_count():
    net = FakeNetwork()
    RoomManager(net.add_node(SERVER)).register_handlers()
    alice, bob, carol = (Room(net.add_node((f"10.0.0.{i}", 7000)), OpenPuzzle(), SERVER,
                              name=name, timeout=0.05)
                         for i, name in enumerate(["alice", "bob", "carol"], start=1))
    for room in (alice, bob, carol):
        room.register_handlers()

    async def run(coro):
        task = asyncio.ensure_future(coro)
        await net.settle()
        return await task

    public = await run(alice.create(capacity=4))
    await run(bob.create(capacity=4, public=False))
    await run(carol.join(public))

    browser = net.add_node(("10.0.0.50", 7000))
    replies = []

    async def on_room_list(msg, reply):
        replies.append(msg["payload"]["rooms"])

    browser.register_handler(M.ROOM_LIST, on_room_list)
    browser.send(SERVER, M.make_msg(M.LIST_ROOMS, None))
    await net.settle()
    assert replies == [[{"room_code": public, "player_count": 2, "capacity": 4,
                         "status": M.STATUS_WAITING}]]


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
