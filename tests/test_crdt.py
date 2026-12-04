"""The board CRDT (src/room/crdt.py) and the Lamport clock it uses (src/common/clock.py).

Plain unit tests, no network: a test merges changes into boards in whatever order it
wants, which is what the network may do.
"""
import itertools

import pytest

from src.common.clock import Stamp
from src.room.crdt import Board, Change, change_from_payload, change_to_payload
from tests.fakes import OpenPuzzle


class OneBlackSquare:
    """Every cell is white except (0, 1)."""

    def is_open(self, cell):
        return cell != (0, 1)


def letters(board):
    """{cell: letter} on a board; an erased cell has ""."""
    return {change.cell: change.letter for change in board.snapshot()}


def test_a_write_shows_at_once_and_only_local_writes_are_sent():
    board = Board(OpenPuzzle(), player_id=3)
    sent, shown = [], []
    board.add_local_listener(sent.append)
    board.add_listener(lambda cell, letter: shown.append((cell, letter)))
    change = board.write((0, 0), "a")
    assert board.get((0, 0)) == "A" and change.stamp == Stamp(1, 3)
    assert board.write((0, 0), "A") is None                     # same letter: no change
    board.merge(Change((1, 1), "B", Stamp(5, 7)))               # another player's change
    assert sent == [change]
    assert shown == [((0, 0), "A"), ((1, 1), "B")]


def test_boards_converge_whatever_order_the_changes_arrive_in():
    alice, bob, carol = Board(OpenPuzzle(), 0), Board(OpenPuzzle(), 1), Board(OpenPuzzle(), 2)
    changes = [
        alice.write((0, 0), "A"),
        bob.write((0, 0), "B"),        # concurrent with alice's: same counter, higher id
        carol.write((0, 1), "C"),
        carol.write((0, 1), ""),       # carol erases her letter
    ]
    results = set()
    for order in itertools.permutations(changes + changes[:1]):  # one arrives twice
        board = Board(OpenPuzzle(), player_id=9)
        for change in order:
            board.merge(change)
        results.add(tuple(sorted(letters(board).items())))
    assert results == {(((0, 0), "B"), ((0, 1), ""))}


def test_the_highest_stamp_wins_and_the_player_id_breaks_ties():
    board = Board(OpenPuzzle(), player_id=9)
    board.merge(Change((0, 0), "X", Stamp(2, 1)))
    board.merge(Change((0, 0), "Y", Stamp(1, 5)))     # lower counter: loses despite the id
    assert board.get((0, 0)) == "X"
    board.merge(Change((0, 0), "Z", Stamp(2, 4)))     # same counter, higher id: wins
    assert board.get((0, 0)) == "Z"


def test_an_erased_letter_does_not_come_back_when_the_old_write_arrives_late():
    alice, bob = Board(OpenPuzzle(), 0), Board(OpenPuzzle(), 1)
    write = alice.write((0, 0), "A")
    erase = alice.write((0, 0), "")
    bob.merge(erase)
    bob.merge(write)
    assert bob.get((0, 0)) == ""


def test_after_merging_a_change_the_next_local_write_wins_over_it():
    board = Board(OpenPuzzle(), player_id=0)
    board.merge(Change((0, 0), "X", Stamp(10, 1)))    # from a player whose clock is ahead
    change = board.write((0, 0), "Y")                 # overwriting the X this player sees
    assert change.stamp == Stamp(11, 0) and board.get((0, 0)) == "Y"


def test_writes_to_black_squares_or_of_anything_but_one_letter_are_rejected():
    board = Board(OneBlackSquare(), player_id=0)
    for cell, letter in [((0, 1), "A"), ((0, 0), "AB"), ((0, 0), "1"), ((0, 0), "Ä")]:
        with pytest.raises(ValueError):
            board.write(cell, letter)
    with pytest.raises(ValueError):
        board.merge(Change((0, 1), "A", Stamp(1, 1)))  # nor from another player
    assert board.snapshot() == []


def test_a_change_survives_the_trip_through_a_cell_update_payload():
    change = Change((3, 4), "Q", Stamp(7, 2))
    assert change_from_payload(change_to_payload(change)) == change
