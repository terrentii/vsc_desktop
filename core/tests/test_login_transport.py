import asyncio

import pytest

from mys_crypto.login import Memory, Peer
from mys_crypto.pqratchet import Ratchet
from mys_decentralized import InMemoryTransport, PAKEError
from mys_decentralized.login import login
from mys_decentralized.protocol import Role

PRS = bytes(range(32))


async def both(a_role=Role.INITIATOR, b_role=Role.RESPONDER, b_prs=PRS, own_a=None, own_b=None):
    ta, tb = InMemoryTransport.connected_pair()

    async def side(t, prs, role, own):
        try:
            return await login(t, prs, role, Memory(), set() if own is None else own)
        finally:
            await t.close()

    return await asyncio.wait_for(asyncio.gather(
        side(ta, PRS, a_role, own_a), side(tb, b_prs, b_role, own_b), return_exceptions=True), 5)


async def test_login_then_messages():
    own = set()
    a, b = await both(own_a=own)
    assert a == b and a.peer is Peer.NEW and not own
    ra, rb = Ratchet(a.root, a.x_seed, a.m_seed, True), Ratchet(b.root, b.x_seed, b.m_seed, False)
    assert rb.decrypt(ra.encrypt(b"")) == b""
    assert ra.decrypt(rb.encrypt("да".encode())) == "да".encode()


@pytest.mark.parametrize("kw", [
    {"b_prs": bytes(32)},
    {"b_role": Role.INITIATOR},
])
async def test_refused(kw):
    a, b = await both(**kw)
    assert isinstance(a, PAKEError) and isinstance(b, Exception)


async def test_device_does_not_talk_to_itself():
    own = set()
    a, b = await both(own_a=own, own_b=own)
    assert isinstance(b, PAKEError) and isinstance(a, Exception) and not own


async def test_mirror_is_refused():
    """Посредник возвращает устройству его же кадры: в версии 1 такой вход принимался."""
    t, mirror = InMemoryTransport.connected_pair()

    async def reflect():
        while True:
            await mirror.send(await mirror.recv())

    task = asyncio.ensure_future(reflect())
    try:
        with pytest.raises(PAKEError):
            await asyncio.wait_for(login(t, PRS, Role.INITIATOR, Memory(), set()), 5)
    finally:
        task.cancel()
