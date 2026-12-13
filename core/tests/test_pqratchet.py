import os
import random

import pytest

from mys_crypto import kem
from mys_crypto.pqratchet import HEADER, MAX_SKIP, OVERHEAD, DecryptError, Ratchet


def pair():
    seeds = os.urandom(32), os.urandom(32), os.urandom(64)
    a, b = Ratchet(*seeds, True), Ratchet(*seeds, False)
    assert a.can_send and not b.can_send
    with pytest.raises(RuntimeError):
        b.encrypt(b"")
    assert b.decrypt(a.encrypt(b"")) == b""
    assert b.can_send
    return a, b


def test_conversation_and_overhead():
    a, b = pair()
    for n in range(6):
        src, dst = (a, b) if n % 2 else (b, a)
        for k in range(3):
            text = f"{n}.{k}".encode()
            blob = src.encrypt(text)
            assert len(blob) == len(text) + OVERHEAD == len(text) + 2312 + 16
            assert dst.decrypt(blob) == text


def test_random_order_loss_and_replay():
    rnd = random.Random(7)
    a, b = pair()
    flight, got, sent = [], set(), 0
    for _ in range(400):
        if rnd.random() < 0.5 or not flight:
            src, dst = rnd.choice([(a, b), (b, a)])
            text = str(sent).encode()
            flight.append((dst, src.encrypt(text), text))
            sent += 1
        else:
            dst, blob, text = flight.pop(rnd.randrange(len(flight)))
            if rnd.random() < 0.15:
                continue
            assert dst.decrypt(blob) == text
            got.add(text)
            with pytest.raises(DecryptError):
                dst.decrypt(blob)
    assert len(got) > 100


def test_tampering_keeps_the_session():
    a, b = pair()
    a.decrypt(b.encrypt(b"x"))
    blob = a.encrypt("текст".encode())  # новая цепочка: важны и A, и ek, и ct
    for pos in (0, 32, 32 + kem.EK, HEADER - 8, HEADER - 1, HEADER, len(blob) - 1):
        bad = bytearray(blob)
        bad[pos] ^= 1
        with pytest.raises(DecryptError):
            b.decrypt(bytes(bad))
    for bad in (b"", blob[:HEADER], bytes(len(blob)), blob[:32] + b"\xff" * kem.EK + blob[32 + kem.EK:]):
        with pytest.raises(DecryptError):
            b.decrypt(bad)
    assert b.decrypt(blob) == "текст".encode()
    again = bytearray(a.encrypt(b"y"))  # та же цепочка, другой ek
    again[40] ^= 1
    with pytest.raises(DecryptError):
        b.decrypt(bytes(again))


def test_skip_limit():
    a, b = pair()
    for _ in range(MAX_SKIP):
        a.encrypt(b"")
    last = a.encrypt(b"ok")
    too_far = a.encrypt(b"no")
    with pytest.raises(DecryptError):
        b.decrypt(too_far)
    assert b.decrypt(last) == b"ok"
    assert b.decrypt(too_far) == b"no"


def test_kem_secret_is_in_the_key(monkeypatch):
    a, b = pair()
    blob = b.encrypt(b"z")
    with monkeypatch.context() as m:
        m.setattr(kem, "decaps", lambda seed, ct: bytes(32))
        with pytest.raises(DecryptError):
            a.decrypt(blob)
    assert a.decrypt(blob) == b"z"
