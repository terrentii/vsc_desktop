import os

import pytest

from mys_crypto import _ristretto, kem, login
from mys_crypto.login import Initiator, LoginError, Memory, Peer, Responder
from mys_crypto.phrase import derive_channel, normalize

PRS = bytes(range(32))


def run(mem_i=Memory(), mem_r=Memory()):
    i = Initiator(PRS, mem_i)
    r = Responder(PRS, i.hs1, mem_r)
    hs3, ri = i.finish(r.hs2)
    return ri, r.finish(hs3)


def test_sizes_and_agreement():
    i = Initiator(PRS)
    r = Responder(PRS, i.hs1)
    hs3, a = i.finish(r.hs2)
    b = r.finish(hs3)
    assert (len(i.hs1), len(r.hs2), len(hs3)) == (1249, 1169, 32)
    assert a == b and a.peer is Peer.NEW
    assert len({a.root, a.x_seed, a.near, a.memory.rs1}) == 4


def test_other_phrase():
    i = Initiator(PRS)
    with pytest.raises(LoginError):
        i.finish(Responder(bytes(32), i.hs1).hs2)


def test_reflection():
    i = Initiator(PRS)
    with pytest.raises(LoginError):
        i.finish(i.hs1)
    with pytest.raises(LoginError):
        Responder(PRS, i.hs1, own={i.point})
    r = Responder(PRS, i.hs1)
    with pytest.raises(LoginError):
        r.finish(r.hs2[-32:])


def test_every_field_is_protected():
    i = Initiator(PRS)
    for pos in (0, 1, 33, 33 + kem.EK, 33 + kem.EK + 16):
        bad = bytearray(i.hs1)
        bad[pos] ^= 1
        with pytest.raises(LoginError):
            i.finish(Responder(PRS, bytes(bad)).hs2)
    r = Responder(PRS, i.hs1)
    for pos in (0, 1, 33, 33 + kem.CT, 33 + kem.CT + 16):
        bad = bytearray(r.hs2)
        bad[pos] ^= 1
        with pytest.raises(LoginError):
            i.finish(bytes(bad))
    hs3, _ = i.finish(r.hs2)
    for bad in (bytes(32), hs3[:-1], b""):
        with pytest.raises(LoginError):
            r.finish(bad)


def test_bad_points_and_keys():
    i = Initiator(PRS)
    zero = i.hs1[:1] + bytes(32) + i.hs1[33:]
    bad_ek = i.hs1[:33] + b"\xff" * kem.EK + i.hs1[-32:]
    for hs1 in (zero, bad_ek, i.hs1[:-1], i.hs1 + b"\0", b""):
        with pytest.raises(LoginError):
            Responder(PRS, hs1)
    hs2 = Responder(PRS, i.hs1).hs2
    for bad in (hs2[:1] + bytes(32) + hs2[33:], hs2[:-1], b""):
        with pytest.raises(LoginError):
            i.finish(bad)


def test_memory_same_and_lost():
    a, b = run()
    a2, b2 = run(a.memory, b.memory)
    assert a2.peer is b2.peer is Peer.SAME and a2.memory == b2.memory
    assert a2.memory.rs2 == a.memory.rs1
    lost, kept = run(Memory(), b2.memory)
    assert (lost.peer, kept.peer) == (Peer.NEW, Peer.CHANGED)
    x, y = run(Memory(os.urandom(32)), b2.memory)
    assert x.peer is y.peer is Peer.CHANGED and x.memory.rs2 is None


def test_memory_survives_lost_hs3_twice():
    a, b = run()
    mem_i, mem_r = a.memory, b.memory
    for _ in range(2):
        i = Initiator(PRS, mem_i)
        mem_i = i.finish(Responder(PRS, i.hs1, mem_r).hs2)[1].memory
    x, y = run(mem_i, mem_r)
    assert x.peer is y.peer is Peer.SAME and x.memory == y.memory
    # и если после обрыва роли поменялись
    x, y = run(mem_r, mem_i)
    assert x.peer is y.peer is Peer.SAME and x.memory == y.memory


def test_memory_is_needed_for_the_key():
    """Знающий фразу, но не память, не выдаёт себя за знакомого, даже подделав метку."""
    a, _ = run()
    i = Initiator(PRS, a.memory)
    r = Responder(PRS, i.hs1)
    forged = r.hs2[:-48] + login._tag_r(a.memory.rs1, i.point, r.hs2[1:33]) + r.hs2[-32:]
    with pytest.raises(LoginError):
        i.finish(forged)


def test_phrase():
    assert normalize("  Ёлка  Мост\tﬁ ") == "елка мост fi".encode()
    room, prs = derive_channel("Елка мост")
    assert derive_channel("ёлка   МОСТ ") == (room, prs)
    assert len(room) == len(prs) == 32 and room != prs
    assert _ristretto.is_valid_point(login._point(prs, _ristretto.scalar_random()))
