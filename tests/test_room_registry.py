import pytest

from src.common import messages as M
from src.server.room_registry import RoomRegistry, hash_key

HOST = ["10.0.0.1", 7000]


def test_create_gives_unique_codes_and_stores_only_the_key_hash():
    reg = RoomRegistry()
    a, key = reg.create("alice", HOST, 4)
    b, _ = reg.create("bob", HOST, 4)
    assert a.room_code != b.room_code
    assert a.key_hash == hash_key(key) and key not in vars(a).values()


def test_public_rooms_leaves_out_private_rooms_but_they_can_still_be_joined():
    reg = RoomRegistry()
    first, _ = reg.create("alice", HOST, 4)
    private, _ = reg.create("bob", HOST, 4, public=False)
    last, _ = reg.create("carol", HOST, 4, public=True)
    assert reg.public_rooms() == [first, last]                  # oldest first
    assert reg.find_for_join(private.room_code) is private


def test_find_for_join_reports_missing_and_full_rooms():
    reg = RoomRegistry()
    record, key = reg.create("alice", HOST, 2)
    assert reg.find_for_join(record.room_code.lower()) is record    # case-insensitive
    with pytest.raises(LookupError, match=M.REASON_ROOM_NOT_FOUND):
        reg.find_for_join("ZZZZZ")
    reg.update(record.room_code, key, ["alice", "bob"], M.STATUS_WAITING, record.epoch)
    with pytest.raises(LookupError, match=M.REASON_ROOM_FULL):
        reg.find_for_join(record.room_code)
    with pytest.raises(LookupError, match=M.REASON_ROOM_FULL):
        reg.find_for_join(record.room_code, "carol")             # new player: full
    assert reg.find_for_join(record.room_code, "bob") is record  # already in: rejoin


def test_update_needs_the_right_key_and_an_empty_room_is_deleted():
    reg = RoomRegistry()
    record, key = reg.create("alice", HOST, 4)
    assert not reg.update(record.room_code, "wrong", [], M.STATUS_WAITING, record.epoch)
    assert reg.update(record.room_code, key, ["alice", "bob"], M.STATUS_ONGOING, record.epoch)
    assert (record.players, record.status) == (["alice", "bob"], M.STATUS_ONGOING)
    assert reg.update(record.room_code, key, [], M.STATUS_ONGOING, record.epoch)
    assert record.room_code not in reg.rooms


def test_update_from_a_replaced_host_is_ignored():
    reg = RoomRegistry()
    record, key = reg.create("alice", HOST, 4)
    old_epoch = record.epoch
    reg.register_host(record.room_code, key, "bob", HOST)
    assert not reg.update(record.room_code, key, [], M.STATUS_COMPLETED, old_epoch)
    assert not reg.update(record.room_code, key, [], M.STATUS_COMPLETED, None)
    assert record.status == M.STATUS_WAITING and record.room_code in reg.rooms
    assert reg.update(record.room_code, key, ["bob"], M.STATUS_ONGOING, record.epoch)


def test_register_host_changes_host_and_bumps_epoch_once():
    reg = RoomRegistry()
    record, key = reg.create("alice", HOST, 4)
    assert reg.register_host(record.room_code, "wrong", "bob", HOST) is None
    assert reg.register_host(record.room_code, key, "bob", ["10.0.0.2", 7000]) == 2
    assert reg.register_host(record.room_code, key, "bob", ["10.0.0.2", 7000]) == 2
    assert (record.host_id, record.host_address) == ("bob", ["10.0.0.2", 7000])


def test_a_room_whose_host_is_lost_is_deleted_unless_it_is_heard_from_again():
    reg = RoomRegistry()
    hosts = [("10.0.0.1", 7000), ("10.0.0.2", 7000), ("10.0.0.3", 7000)]  # tuples, as from
    silent, _ = reg.create("alice", list(hosts[0]), 4)                    # the transport
    taken_over, key_t = reg.create("bob", list(hosts[1]), 4)
    updated, key_u = reg.create("carol", list(hosts[2]), 4)
    assert reg.host_lost(("10.0.0.9", 7000)) == []                        # hosts no room
    marks = dict(pair for host in hosts for pair in reg.host_lost(host))
    reg.register_host(taken_over.room_code, key_t, "dave", ["10.0.0.4", 7000])
    reg.update(updated.room_code, key_u, ["carol"], M.STATUS_ONGOING, updated.epoch)
    for code, mark in marks.items():
        reg.remove_abandoned(code, mark)
    assert list(reg.rooms) == [taken_over.room_code, updated.room_code]


def test_an_earlier_host_lost_mark_cannot_cut_a_later_wait_short():
    reg = RoomRegistry()
    record, key = reg.create("alice", HOST, 4)
    [(code, first)] = reg.host_lost(tuple(HOST))
    reg.update(code, key, ["alice"], M.STATUS_WAITING, record.epoch)    # heard from again
    [(_, second)] = reg.host_lost(tuple(HOST))                          # and lost again
    assert not reg.remove_abandoned(code, first)
    assert reg.remove_abandoned(code, second)