"""MVP scenarios: create, join, rejoin, leave, start the game, edit cells.

Runs the real RoomManager and real Room objects on the in-memory network.
"""
import asyncio

import pytest

from src.common import messages as M
from src.room.membership import Room, RoomError
from src.server.room_manager import RoomManager
from tests.fakes import FakeGrid, FakeNetwork

SERVER = ("10.0.0.100", 9000)


class Cluster:
    def __init__(self):
        self.net = FakeNetwork()
        self.server = RoomManager(self.net.add_node(SERVER))
        self.server.register_handlers()
        self.next_ip = 1

    def player(self, player_id):
        node = self.net.add_node((f"10.0.0.{self.next_ip}", 7000))
        self.next_ip += 1
        room = Room(node, player_id, FakeGrid(player_id), SERVER, timeout=0.05)
        room.register_handlers()
        return room

    async def run(self, coro):
        """Run a Room action while the network delivers its messages."""
        task = asyncio.ensure_future(coro)
        await self.net.settle()
        return await task

    def record(self, code):
        return self.server.registry.rooms.get(code)


@pytest.fixture
async def room():
    """Server + alice (host) + bob + carol, all in one room with space for one more."""
    c = Cluster()
    alice, bob, carol = c.player("alice"), c.player("bob"), c.player("carol")
    code = await c.run(alice.create(capacity=4))   # explicit: don't depend on the default
    await c.run(bob.join(code))
    await c.run(carol.join(code))
    return c, alice, bob, carol, code


# --- create --------------------------------------------------------------------
async def test_create_makes_the_creator_host():
    c = Cluster()
    alice = c.player("alice")
    code = await c.run(alice.create(capacity=5))
    assert alice.is_host() and alice.status() == M.STATUS_WAITING and alice.peers() == {}
    record = c.record(code)
    assert (record.host_id, record.capacity, record.players) == ("alice", 5, ["alice"])


# --- join ----------------------------------------------------------------------
async def test_everyone_knows_everyone_after_joining(room):
    c, alice, bob, carol, code = room
    assert set(alice.peers()) == {"bob", "carol"}
    assert set(bob.peers()) == {"alice", "carol"}
    assert set(carol.peers()) == {"alice", "bob"}
    assert bob.host_id() == carol.host_id() == "alice"
    assert c.record(code).players == ["alice", "bob", "carol"]


async def test_join_message_sequence():
    c = Cluster()
    alice, bob = c.player("alice"), c.player("bob")
    code = await c.run(alice.create())
    c.net.log.clear()
    await c.run(bob.join(code))
    a, b = alice.node.address, bob.node.address
    assert c.net.log == [(b, SERVER, M.JOIN_ROOM), (SERVER, b, M.JOIN_REDIRECT),
                         (b, a, M.JOIN_REQUEST), (a, b, M.JOIN_ACCEPT),
                         (a, SERVER, M.ROOM_UPDATE)]


async def test_joiner_gets_the_current_board():
    c = Cluster()
    alice, bob = c.player("alice"), c.player("bob")
    code = await c.run(alice.create())
    alice.grid.local_edit(0, 0, "X")
    await c.run(bob.join(code))
    assert bob.grid.letters() == {"0,0": "X"}


async def test_two_players_joining_at_once_both_get_in():
    c = Cluster()
    alice, bob, carol = c.player("alice"), c.player("bob"), c.player("carol")
    code = await c.run(alice.create(capacity=3))
    await c.run(asyncio.gather(bob.join(code), carol.join(code)))
    assert set(bob.peers()) == {"alice", "carol"} and set(carol.peers()) == {"alice", "bob"}


# --- capacity can never be exceeded ----------------------------------------------
async def send_join_request_directly(c, host, player_id, code):
    """Skip the server's check and ask the host directly, like a modified client could."""
    replies = []

    async def reply(m):
        replies.append(m)

    msg = M.make_msg(M.JOIN_REQUEST, player_id,
                     {"player_id": player_id, "address": ["10.0.0.99", 7000]}, room_code=code)
    await host.node.handlers[M.JOIN_REQUEST](msg, reply)
    return replies[0]


async def test_two_joins_racing_for_the_last_slot_only_one_gets_in():
    c = Cluster()
    alice, bob, carol = c.player("alice"), c.player("bob"), c.player("carol")
    code = await c.run(alice.create(capacity=2))
    results = await c.run(asyncio.gather(bob.join(code), carol.join(code),
                                         return_exceptions=True))
    failed = [r for r in results if isinstance(r, RoomError)]
    assert len(failed) == 1 and failed[0].reason == M.REASON_ROOM_FULL
    assert len(alice.peers()) == 1 and c.record(code).players == sorted(["alice", *alice.peers()])


async def test_host_refuses_a_new_player_when_full_even_without_the_server_check():
    c = Cluster()
    alice, bob = c.player("alice"), c.player("bob")
    code = await c.run(alice.create(capacity=2))
    await c.run(bob.join(code))
    answer = await send_join_request_directly(c, alice, "mallory", code)
    assert answer["type"] == M.JOIN_REJECT
    assert answer["payload"]["reason"] == M.REASON_ROOM_FULL
    assert set(alice.peers()) == {"bob"}


async def test_a_new_host_after_an_election_enforces_the_same_capacity():
    c = Cluster()
    alice, bob, carol = c.player("alice"), c.player("bob"), c.player("carol")
    code = await c.run(alice.create(capacity=3))
    await c.run(bob.join(code))
    await c.run(carol.join(code))

    async def bully_stand_in():
        for player in (bob, carol):
            await player.set_host("carol")

    bob.on_host_lost = carol.on_host_lost = bully_stand_in
    await c.run(alice.leave())
    assert carol.is_host() and carol.capacity == 3
    await c.run(c.player("dave").join(code))     # back to 3 players
    answer = await send_join_request_directly(c, carol, "erin", code)
    assert answer["payload"]["reason"] == M.REASON_ROOM_FULL


async def test_join_errors():
    c = Cluster()
    alice, bob, carol = c.player("alice"), c.player("bob"), c.player("carol")
    with pytest.raises(RoomError, match=M.REASON_ROOM_NOT_FOUND):
        await c.run(bob.join("ZZZZZ"))
    code = await c.run(alice.create(capacity=2))
    await c.run(bob.join(code))
    with pytest.raises(RoomError, match=M.REASON_ROOM_FULL):
        await c.run(carol.join(code))
    assert not carol.in_room


async def test_join_times_out_if_the_host_does_not_answer():
    c = Cluster()
    alice, bob = c.player("alice"), c.player("bob")
    code = await c.run(alice.create())
    c.net.crash(alice.node.address)
    with pytest.raises(RoomError, match=M.REASON_TIMEOUT):
        await c.run(bob.join(code))


async def test_a_taken_player_id_is_rejected(room):
    c, alice, bob, carol, code = room
    impostor = c.player("bob")
    with pytest.raises(RoomError, match=M.REASON_DUPLICATE_PLAYER_ID):
        await c.run(impostor.join(code))


async def test_a_disconnected_player_rejoins_with_the_room_key(room):
    c, alice, bob, carol, code = room
    c.net.crash(bob.node.address)              # bob's process dies without leaving
    new_bob = c.player("bob")                  # restarted, new address, same id
    await c.run(new_bob.join(code, room_key=bob.room_key))
    assert alice.peers()["bob"] == carol.peers()["bob"] == new_bob.node.address
    assert set(new_bob.peers()) == {"alice", "carol"}


async def test_rejoin_and_duplicate_check_work_in_a_full_room():
    c = Cluster()
    alice, bob = c.player("alice"), c.player("bob")
    code = await c.run(alice.create(capacity=2))
    await c.run(bob.join(code))                    # the room is now full
    impostor = c.player("bob")
    with pytest.raises(RoomError, match=M.REASON_DUPLICATE_PLAYER_ID):
        await c.run(impostor.join(code))           # not hidden behind room_full
    c.net.crash(bob.node.address)
    new_bob = c.player("bob")
    await c.run(new_bob.join(code, room_key=bob.room_key))
    assert alice.peers()["bob"] == new_bob.node.address
    stranger = c.player("carol")
    with pytest.raises(RoomError, match=M.REASON_ROOM_FULL):
        await c.run(stranger.join(code))           # still full for anyone new


async def test_a_player_who_left_can_join_again(room):
    c, alice, bob, carol, code = room
    await c.run(bob.leave())
    await c.run(bob.join(code))
    assert set(alice.peers()) == {"bob", "carol"} and bob.in_room


# --- play ----------------------------------------------------------------------
async def test_start_game_reaches_everyone_and_the_server(room):
    c, alice, bob, carol, code = room
    with pytest.raises(RoomError):
        await bob.start_game("p1")              # only the host can start
    await c.run(alice.start_game("p1"))
    assert alice.status() == bob.status() == carol.status() == M.STATUS_ONGOING
    assert bob.puzzle_id == "p1" and c.record(code).status == M.STATUS_ONGOING


async def test_a_player_joining_mid_game_sees_the_game(room):
    c, alice, bob, carol, code = room
    await c.run(alice.start_game("p1"))
    await c.run(bob.edit(1, 1, "Q"))
    dave = c.player("dave")
    await c.run(dave.join(code))
    assert dave.status() == M.STATUS_ONGOING and dave.puzzle_id == "p1"
    assert dave.grid.letters() == {"1,1": "Q"}


async def test_edits_reach_every_board(room):
    c, alice, bob, carol, code = room
    await c.run(bob.edit(0, 0, "A"))
    await c.run(carol.edit(0, 1, "B"))
    assert alice.grid.letters() == bob.grid.letters() == carol.grid.letters() == \
        {"0,0": "A", "0,1": "B"}


async def test_concurrent_edits_to_one_cell_converge(room):
    c, alice, bob, carol, code = room
    await bob.edit(2, 2, "B")                  # neither has seen the other's edit yet
    await carol.edit(2, 2, "C")
    await c.net.settle()
    assert alice.grid.letters() == bob.grid.letters() == carol.grid.letters()


# --- leave ---------------------------------------------------------------------
async def test_a_player_leaving_is_removed_everywhere(room):
    c, alice, bob, carol, code = room
    await c.run(bob.leave())
    assert set(alice.peers()) == {"carol"} and set(carol.peers()) == {"alice"}
    assert c.record(code).players == ["alice", "carol"] and not bob.in_room


async def test_the_last_player_leaving_deletes_the_room(room):
    c, alice, bob, carol, code = room
    for player in (bob, carol, alice):
        await c.run(player.leave())
    assert c.record(code) is None


async def test_host_leaving_triggers_an_election_and_the_new_host_registers(room):
    c, alice, bob, carol, code = room

    async def bully_stand_in():                # what Person C's bully will do
        for player in (bob, carol):
            await player.set_host("carol")     # highest id wins

    bob.on_host_lost = carol.on_host_lost = bully_stand_in
    await c.run(alice.leave())
    assert bob.host_id() == "carol" and carol.is_host()
    record = c.record(code)
    assert (record.host_id, record.epoch, record.players) == ("carol", 2, ["bob", "carol"])
    dave = c.player("dave")                    # the server now sends joiners to carol
    await c.run(dave.join(code))
    assert set(dave.peers()) == {"bob", "carol"}