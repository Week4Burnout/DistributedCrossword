"""MVP scenarios: create, join, leave, start the game, edit cells.

Runs the real RoomManager and real Room objects on the in-memory network.

Identities: the host hands out an integer player_id in join order (the creator is 0),
so after `alice` creates and `bob` then `carol` join, their ids are 0, 1, 2. Tests
assert on those ids (and on names() when the id would be noise). Editing a cell is
`room.board.write((row, col), "X")`; the board broadcasts the change to the peers.
"""
import asyncio

import pytest

from src.common import messages as M
from src.room.membership import Room, RoomError
from src.server.room_manager import RoomManager
from tests.fakes import FakeNetwork, OpenPuzzle

SERVER = ("10.0.0.100", 9000)
PUZZLE = OpenPuzzle()


def letters(room):
    """{cell: letter} currently on a room's board."""
    return {change.cell: change.letter for change in room.board.snapshot()}


class Cluster:
    def __init__(self):
        self.net = FakeNetwork()
        self.server = RoomManager(self.net.add_node(SERVER))
        self.server.register_handlers()
        self.next_ip = 1

    def player(self, name):
        node = self.net.add_node((f"10.0.0.{self.next_ip}", 7000))
        self.next_ip += 1
        room = Room(node, PUZZLE, SERVER, name=name, timeout=0.05)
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
    """Server + alice (host, id 0) + bob (1) + carol (2), room for one more (capacity 4)."""
    c = Cluster()
    alice, bob, carol = c.player("alice"), c.player("bob"), c.player("carol")
    code = await c.run(alice.create(capacity=4))
    await c.run(bob.join(code))
    await c.run(carol.join(code))
    return c, alice, bob, carol, code


# --- create --------------------------------------------------------------------
async def test_create_makes_the_creator_host():
    c = Cluster()
    alice = c.player("alice")
    code = await c.run(alice.create(capacity=5))
    assert alice.is_host() and alice.status() == M.STATUS_WAITING and alice.peers() == {}
    assert alice.player_id == 0 and alice.host_id() == 0
    record = c.record(code)
    assert (record.host_id, record.capacity, record.players) == (0, 5, [0])


# --- join ----------------------------------------------------------------------
async def test_everyone_knows_everyone_after_joining(room):
    c, alice, bob, carol, code = room
    assert alice.player_id == 0 and bob.player_id == 1 and carol.player_id == 2
    assert set(alice.peers()) == {1, 2}
    assert set(bob.peers()) == {0, 2}
    assert set(carol.peers()) == {0, 1}
    assert bob.host_id() == carol.host_id() == 0
    assert carol.names() == {0: "alice", 1: "bob", 2: "carol"}
    assert c.record(code).players == [0, 1, 2]


async def test_join_message_sequence():
    c = Cluster()
    alice, bob = c.player("alice"), c.player("bob")
    code = await c.run(alice.create())
    c.net.log.clear()
    await c.run(bob.join(code))
    a, b = alice.node.address, bob.node.address
    # server redirect, then the host's accept, then the host updates the server, then
    # the joiner greets each peer and gets that peer's up-to-date board back.
    assert c.net.log == [(b, SERVER, M.JOIN_ROOM), (SERVER, b, M.JOIN_REDIRECT),
                         (b, a, M.JOIN_REQUEST), (a, b, M.JOIN_ACCEPT),
                         (a, SERVER, M.ROOM_UPDATE),
                         (b, a, M.HELLO), (a, b, M.GRID_SNAPSHOT)]


async def test_two_players_joining_at_once_both_get_in():
    c = Cluster()
    alice, bob, carol = c.player("alice"), c.player("bob"), c.player("carol")
    code = await c.run(alice.create(capacity=3))
    await c.run(asyncio.gather(bob.join(code), carol.join(code)))
    assert set(bob.peers()) == {alice.player_id, carol.player_id}
    assert set(carol.peers()) == {alice.player_id, bob.player_id}


# --- capacity can never be exceeded ----------------------------------------------
async def send_join_request_directly(host, name, code):
    """Skip the server's check and ask the host directly, like a modified client could."""
    replies = []

    async def reply(m):
        replies.append(m)

    msg = M.make_msg(M.JOIN_REQUEST, None,
                     {"address": ["10.0.0.99", 7000], "name": name}, room_code=code)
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
    assert len(alice.peers()) == 1
    assert c.record(code).players == sorted([alice.player_id, *alice.peers()])


async def test_host_refuses_a_new_player_when_full_even_without_the_server_check():
    c = Cluster()
    alice, bob = c.player("alice"), c.player("bob")
    code = await c.run(alice.create(capacity=2))
    await c.run(bob.join(code))
    answer = await send_join_request_directly(alice, "mallory", code)
    assert answer["type"] == M.JOIN_REJECT
    assert answer["payload"]["reason"] == M.REASON_ROOM_FULL
    assert set(alice.peers()) == {bob.player_id}


async def test_a_new_host_after_an_election_enforces_the_same_capacity():
    c = Cluster()
    alice, bob, carol = c.player("alice"), c.player("bob"), c.player("carol")
    code = await c.run(alice.create(capacity=3))
    await c.run(bob.join(code))
    await c.run(carol.join(code))

    def bully_stand_in():
        for player in (bob, carol):
            asyncio.ensure_future(player.set_host(carol.player_id))

    bob.on_host_lost = carol.on_host_lost = bully_stand_in
    await c.run(alice.leave())
    assert carol.is_host() and carol.capacity == 3
    await c.run(c.player("dave").join(code))          # back to 3 players
    answer = await send_join_request_directly(carol, "erin", code)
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


async def test_a_player_who_left_can_join_again(room):
    c, alice, bob, carol, code = room
    await c.run(bob.leave())
    await c.run(bob.join(code))                        # comes back with a fresh id
    assert bob.in_room and bob.player_id == 3
    assert sorted(alice.names().values()) == ["alice", "bob", "carol"]
    assert set(alice.peers()) == {carol.player_id, bob.player_id}


# --- play ----------------------------------------------------------------------
async def test_start_game_reaches_everyone_and_the_server(room):
    c, alice, bob, carol, code = room
    with pytest.raises(RoomError):
        await bob.start_game("p1")                     # only the host can start
    await c.run(alice.start_game("p1"))
    assert alice.status() == bob.status() == carol.status() == M.STATUS_ONGOING
    assert bob.puzzle_id == "p1" and c.record(code).status == M.STATUS_ONGOING


async def test_start_game_from_a_player_who_is_not_the_host_is_ignored(room):
    c, alice, bob, carol, code = room
    msg = M.make_msg(M.START_GAME, bob.player_id, {"puzzle_id": "p1"}, room_code=code)
    await c.run(bob.node.send(carol.node.address, msg))
    assert carol.status() == M.STATUS_WAITING and carol.puzzle_id is None


async def test_start_game_tells_everyones_listeners(room):
    c, alice, bob, carol, code = room
    seen = {room.name: [] for room in (alice, bob)}
    for room in (alice, bob):
        room.add_listener(lambda room=room: seen[room.name].append(room.status()))
    await c.run(alice.start_game("p1"))
    assert seen == {"alice": [M.STATUS_ONGOING], "bob": [M.STATUS_ONGOING]}


async def test_a_listener_can_remove_itself_without_the_next_one_missing_out(room):
    c, alice, bob, carol, code = room
    calls = []

    def once():
        calls.append("once")
        alice.remove_listener(once)

    alice.add_listener(once)
    alice.add_listener(lambda: calls.append("always"))
    await c.run(alice.start_game("p1"))
    assert calls == ["once", "always"]


async def test_a_player_joining_mid_game_sees_the_game(room):
    c, alice, bob, carol, code = room
    await c.run(alice.start_game("p1"))
    alice.board.write((0, 0), "X")
    bob.board.write((1, 1), "Q")
    await c.net.settle()
    dave = c.player("dave")
    await c.run(dave.join(code))
    assert dave.status() == M.STATUS_ONGOING and dave.puzzle_id == "p1"
    assert letters(dave) == {(0, 0): "X", (1, 1): "Q"}


async def test_edits_reach_every_board(room):
    c, alice, bob, carol, code = room
    bob.board.write((0, 0), "A")
    carol.board.write((0, 1), "B")
    await c.net.settle()
    assert letters(alice) == letters(bob) == letters(carol) == {(0, 0): "A", (0, 1): "B"}


async def test_concurrent_edits_to_one_cell_converge(room):
    c, alice, bob, carol, code = room
    bob.board.write((2, 2), "B")                       # neither has seen the other's edit yet
    carol.board.write((2, 2), "C")
    await c.net.settle()
    assert letters(alice) == letters(bob) == letters(carol)


# --- leave ---------------------------------------------------------------------
async def test_a_player_leaving_is_removed_everywhere(room):
    c, alice, bob, carol, code = room
    await c.run(bob.leave())
    assert set(alice.peers()) == {carol.player_id} and set(carol.peers()) == {alice.player_id}
    assert c.record(code).players == [alice.player_id, carol.player_id] and not bob.in_room


async def test_the_last_player_leaving_deletes_the_room(room):
    c, alice, bob, carol, code = room
    for player in (bob, carol, alice):
        await c.run(player.leave())
    assert c.record(code) is None


async def test_the_server_ignores_updates_from_a_replaced_host(room):
    c, alice, bob, carol, code = room
    c.server.registry.register_host(code, alice.room_key, bob.player_id, list(bob.node.address))
    await c.run(alice.start_game("p1"))                # alice still believes she is the host
    assert c.record(code).status == M.STATUS_WAITING


async def test_host_leaving_triggers_an_election_and_the_new_host_registers(room):
    c, alice, bob, carol, code = room

    def bully_stand_in():
        for player in (bob, carol):
            asyncio.ensure_future(player.set_host(carol.player_id))

    bob.on_host_lost = carol.on_host_lost = bully_stand_in
    await c.run(alice.leave())
    assert bob.host_id() == carol.player_id and carol.is_host()
    record = c.record(code)
    assert (record.host_id, record.epoch, record.players) == \
        (carol.player_id, 2, [bob.player_id, carol.player_id])
    dave = c.player("dave")                            # the server now sends joiners to carol
    await c.run(dave.join(code))
    assert set(dave.peers()) == {bob.player_id, carol.player_id}


# --- check solution --------------------------------------------------------------
async def test_check_solution_completes_the_game_for_everyone(room):
    c, alice, bob, carol, code = room
    await c.run(alice.start_game("p1"))
    # OpenPuzzle has no grid, so give the rooms a 1x2 puzzle whose answer is "HI".
    answer = {(0, 0): "H", (0, 1): "I"}
    for r in (alice, bob, carol):
        r.puzzle = type("P", (), {"is_open": lambda s, cell: True,
                                  "is_solved": lambda s, get: all(get(k) == v for k, v in answer.items())})()
    bob.board.write((0, 0), "H")
    bob.board.write((0, 1), "X")
    await c.net.settle()
    assert not await c.run(bob.check_solution())       # wrong: still ongoing
    assert alice.status() == bob.status() == M.STATUS_ONGOING
    bob.board.write((0, 1), "I")
    await c.net.settle()
    assert await c.run(bob.check_solution())
    assert alice.status() == bob.status() == carol.status() == M.STATUS_COMPLETED
    assert c.record(code).status == M.STATUS_COMPLETED


# --- moving from one game to the next --------------------------------------------
class SolvablePuzzle(OpenPuzzle):
    """An unsolved puzzle."""

    def __init__(self, puzzle_id, answer):
        self.id = puzzle_id
        self.answer = answer

    def is_solved(self, get):
        return all(get(cell) == letter for cell, letter in self.answer.items())


P1 = SolvablePuzzle("p1", {(0, 0): "H", (0, 1): "I"})
P2 = SolvablePuzzle("p2", {(0, 0): "O", (0, 1): "K"})
PUZZLES = {"p1": P1, "p2": P2}


@pytest.fixture
async def game(room):
    """A room fixture containing P1, with the next puzzle being P2."""
    c, alice, bob, carol, code = room
    for r in (alice, bob, carol):
        r.puzzle = P1
        r.puzzle_ids = lambda: sorted(PUZZLES)
        r.load_puzzle = PUZZLES.__getitem__
    await c.run(alice.start_game("p1"))
    return room


async def hold_msg(c, sender, receiver, msg_type):
    """Take the queued `msg_type` message from `sender` to `receiver` out of the network,
    as if its link were slow. Deliver it later with `c.net.queue.append(held)`."""
    for _ in range(3):
        await asyncio.sleep(0)                         # let background broadcasts queue up
    for item in c.net.queue:
        src, dst, msg = item
        if (src, dst, msg["type"]) == (sender.node.address, receiver.node.address, msg_type):
            c.net.queue.remove(item)
            return item
    raise AssertionError(f"no {msg_type} queued from {sender.name} to {receiver.name}")


async def bob_types_the_solution(c, bob):
    bob.board.write((0, 0), "H")
    bob.board.write((0, 1), "I")
    await c.net.settle()


async def test_new_game_after_completion_moves_everyone_to_the_next_puzzle(game):
    c, alice, bob, carol, code = game
    await bob_types_the_solution(c, bob)
    await c.run(bob.check_solution())
    await c.run(alice.new_game())
    assert alice.puzzle_id == bob.puzzle_id == carol.puzzle_id == "p2"
    assert alice.status() == bob.status() == carol.status() == M.STATUS_ONGOING
    assert letters(alice) == letters(bob) == letters(carol) == {}
    assert c.record(code).status == M.STATUS_ONGOING


async def test_only_the_host_can_start_a_new_game(game):
    c, alice, bob, carol, code = game
    await bob_types_the_solution(c, bob)
    await c.run(bob.check_solution())
    with pytest.raises(RoomError, match="not_host"):
        await bob.new_game()
    assert bob.puzzle_id == "p1" and bob.status() == M.STATUS_COMPLETED


async def test_a_new_game_cannot_start_before_the_puzzle_is_completed(game):
    c, alice, bob, carol, code = game
    with pytest.raises(RoomError, match="not_completed"):
        await alice.new_game()
    await c.net.settle()
    assert alice.puzzle_id == bob.puzzle_id == carol.puzzle_id == "p1"
    assert alice.status() == bob.status() == carol.status() == M.STATUS_ONGOING


async def test_start_game_arriving_before_puzzle_completed_starts_a_new_game(game):
    c, alice, bob, carol, code = game
    await bob_types_the_solution(c, bob)
    assert await bob.check_solution()
    late_msg = await hold_msg(c, bob, carol, M.PUZZLE_COMPLETED)
    await c.net.settle()
    await c.run(alice.new_game())
    c.net.queue.append(late_msg)
    await c.net.settle()
    assert carol.puzzle_id == "p2"
    assert carol.status() == M.STATUS_ONGOING
    assert letters(carol) == {}


async def test_other_players_letters_are_kept_when_a_player_reaches_the_first_game_late(room):
    c, alice, bob, carol, code = room
    await alice.start_game("p1")
    late_msg = await hold_msg(c, alice, carol, M.START_GAME)
    await c.net.settle()
    bob.board.write((0, 0), "O")
    await c.net.settle()
    c.net.queue.append(late_msg)
    await c.net.settle()
    assert alice.status() == bob.status() == carol.status() == M.STATUS_ONGOING
    assert letters(alice) == letters(bob) == letters(carol) == {(0, 0): "O"}
