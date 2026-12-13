"""Вход версии 2 поверх готового соединения (docs/protocol-v2.md, раздел 5)."""

from mys_crypto.login import Initiator, LoginError, LoginResult, Memory, Responder

from .errors import PAKEError
from .protocol import Hs1, Hs2, Hs3, Role, decode_message, encode_message
from .transport import Transport


async def _recv(transport: Transport, kind: type) -> bytes:
    msg, _ = decode_message(await transport.recv())
    if not isinstance(msg, kind):
        raise PAKEError(f"ожидался {kind.__name__}")
    return msg.body


async def login(transport: Transport, prs: bytes, role: Role, memory: Memory, own: set[bytes]) -> LoginResult:
    """own — общий на всё приложение набор точек незаконченных входов."""
    try:
        if role == Role.INITIATOR:
            me = Initiator(prs, memory)
            own.add(me.point)
            try:
                await transport.send(encode_message(Hs1(me.hs1)))
                hs3, result = me.finish(await _recv(transport, Hs2))
                await transport.send(encode_message(Hs3(hs3)))
                return result
            finally:
                own.discard(me.point)
        peer = Responder(prs, await _recv(transport, Hs1), memory, own)
        await transport.send(encode_message(Hs2(peer.hs2)))
        return peer.finish(await _recv(transport, Hs3))
    except LoginError as exc:
        raise PAKEError(str(exc)) from exc
