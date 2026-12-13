"""Тесты wire-протокола: фрейминг, сериализация сообщений."""

import pytest

from mys_decentralized import protocol as p
from mys_decentralized.errors import TransportError


def test_legacy_room_id():
    """Посчитано версией 1.0.2: иначе старые каналы не узнать."""
    assert p.legacy_room_id("  тестовая фраза ").hex() == "ebab3d7b83d7d3e4566a527be974f946b38366600fec0edc4e25a57c35e5a33d"
    assert p.legacy_room_id("Тестовая фраза") != p.legacy_room_id("тестовая фраза")


# Фрейминг

def test_frame_round_trip():
    frame = p.encode_frame(p.MsgType.DATA, b"opaque-payload", flags=3)
    mtype, flags, payload, consumed = p.decode_frame(frame)
    assert mtype == p.MsgType.DATA
    assert flags == 3
    assert payload == b"opaque-payload"
    assert consumed == len(frame)


def test_decode_frame_leaves_trailing_bytes():
    frame = p.encode_frame(p.MsgType.RELAY, b"abc")
    buf = frame + b"next-frame-start"
    mtype, _flags, payload, consumed = p.decode_frame(buf)
    assert mtype == p.MsgType.RELAY and payload == b"abc"
    assert buf[consumed:] == b"next-frame-start"


def test_decode_frame_rejects_truncated_header():
    with pytest.raises(TransportError):
        p.decode_frame(b"\x01\x00\x00")  # короче 6-байтового заголовка


def test_decode_frame_rejects_incomplete_payload():
    frame = p.encode_frame(p.MsgType.DATA, b"12345")
    with pytest.raises(TransportError):
        p.decode_frame(frame[:-2])  # length обещает больше, чем есть


# Сериализация сообщений

def test_hello_round_trip():
    msg = p.Hello(room_id=b"r" * 32, candidates=[("127.0.0.1", 5000), ("10.0.0.2", 6001)])
    frame = p.encode_message(msg)
    out, consumed = p.decode_message(frame)
    assert out == msg and consumed == len(frame)


def test_pair_round_trip():
    msg = p.Pair(role=p.Role.RESPONDER, peer_candidates=[("192.168.1.5", 7000)])
    out, _ = p.decode_message(p.encode_message(msg))
    assert out == msg


def test_login_frames_round_trip():
    for kind in (p.Hs1, p.Hs2, p.Hs3):
        out, _ = p.decode_message(p.encode_message(kind(b"body")))
        assert type(out) is kind and out == kind(b"body")


def test_data_round_trip():
    msg = p.Data(sealed=b"\x00\x01\x02sealed-blob")
    out, _ = p.decode_message(p.encode_message(msg))
    assert out == msg


def test_relay_round_trip():
    msg = p.Relay(payload=b"forwarded-bytes")
    out, _ = p.decode_message(p.encode_message(msg))
    assert out == msg


def test_punch_round_trip():
    out, _ = p.decode_message(p.encode_message(p.Punch()))
    assert isinstance(out, p.Punch)
    ack, _ = p.decode_message(p.encode_message(p.PunchAck()))
    assert isinstance(ack, p.PunchAck)


def test_peer_left_round_trip():
    out, _ = p.decode_message(p.encode_message(p.PeerLeft()))
    assert isinstance(out, p.PeerLeft)


def test_decode_message_unknown_type_rejected():
    raw = bytes([0xFE, 0, 0, 0, 0, 0])  # тип 0xFE не определён
    with pytest.raises(TransportError):
        p.decode_message(raw)
