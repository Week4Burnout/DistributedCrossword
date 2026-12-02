import pytest

from src.common import messages as M


def test_encode_decode_roundtrip_is_one_json_line():
    msg = M.make_msg(M.HELLO, "alice", {"address": ["10.0.0.1", 7000], "name": "alice"},
                     room_code="ABCDE", epoch=1)
    line = M.encode(msg)
    # One message = one websocket text frame: a single JSON string, no newlines.
    assert isinstance(line, str) and "\n" not in line
    assert M.decode(line) == msg


def test_make_msg_fills_the_whole_envelope():
    msg = M.make_msg(M.LEAVE_ROOM, "alice")
    assert set(msg) == {"type", "from", "room_code", "epoch", "payload"}
    assert set(msg) == set(M.ENVELOPE_FIELDS)


@pytest.mark.parametrize("line", [b"not json\n", b'{"type": "HELLO"}\n'])
def test_decode_rejects_invalid_messages(line):
    with pytest.raises(ValueError):
        M.decode(line)


def test_validate_names_the_missing_payload_field():
    msg = M.make_msg(M.JOIN_REQUEST, "alice", {"player_id": "alice"})
    with pytest.raises(ValueError, match="address"):
        M.validate(msg)