"""Double Ratchet, где каждая смена ключей идёт через X25519 и ML-KEM-768 вместе.

Формат: docs/protocol-v2.md, раздел 7. Состояние живёт только в памяти.
"""

import hashlib
from dataclasses import dataclass, field, replace

from cryptography.exceptions import InvalidTag

from . import kem
from .login import lv, mac
from .primitives import (aead_decrypt, aead_encrypt, generate_x25519_keypair, hkdf, x25519_keypair_from_seed,
                         x25519_shared)

KEYS = 32 + kem.EK + kem.CT
HEADER = KEYS + 4 + 4
OVERHEAD = HEADER + 16
MAX_SKIP = 1000
MAX_SKIP_SESSION = 2000


class DecryptError(Exception):
    """Сообщение повреждено, подделано или уже было прочитано."""


@dataclass
class _State:
    rk: bytes
    a: bytes                    # свой закрытый X25519
    dk: bytes                   # свой закрытый ML-KEM
    ek: bytes                   # и открытый к нему
    keys: bytes = b""           # A ‖ ek ‖ ct для заголовка
    peer: bytes = b""           # последний A собеседника
    cks: bytes | None = None
    ckr: bytes | None = None
    ns: int = 0
    nr: int = 0
    pn: int = 0
    skipped: dict[tuple[bytes, int], bytes] = field(default_factory=dict)


def _kdf(rk: bytes, dh: bytes, ss: bytes, ctx: bytes) -> tuple[bytes, bytes]:
    out = hkdf(lv(dh) + lv(ss), 64, rk, b"mys2-ratchet" + hashlib.sha512(ctx).digest())
    return out[:32], out[32:]


def _crypt(fn, mk: bytes, data: bytes, header: bytes) -> bytes:
    k = hkdf(mk, 44, b"", b"mys2-message")
    return fn(k[:32], k[32:], data, b"mys2-data" + header)


def _send_step(s: _State, peer_a: bytes, peer_ek: bytes) -> None:
    s.a, pub = generate_x25519_keypair()
    s.dk, s.ek = kem.keypair()
    ss, ct = kem.encaps(peer_ek)
    s.keys = pub + s.ek + ct
    s.rk, s.cks = _kdf(s.rk, x25519_shared(s.a, peer_a), ss, s.keys + peer_ek)
    s.pn, s.ns = s.ns, 0


def _skip(s: _State, until: int) -> None:
    if s.ckr is None:
        return
    if until - s.nr > MAX_SKIP:
        raise DecryptError("пропущено слишком много сообщений")
    while s.nr < until:
        s.skipped[s.peer, s.nr] = mac(s.ckr, b"\x01")
        s.ckr = mac(s.ckr, b"\x02")
        s.nr += 1
    while len(s.skipped) > MAX_SKIP_SESSION:
        del s.skipped[next(iter(s.skipped))]


class Ratchet:
    def __init__(self, root: bytes, x_seed: bytes, m_seed: bytes, initiator: bool):
        a, pub = x25519_keypair_from_seed(x_seed)
        dk, ek = kem.keypair(m_seed)
        self._s = _State(root, a, dk, ek)
        if initiator:
            _send_step(self._s, pub, ek)

    @property
    def can_send(self) -> bool:
        """Отвечающий пишет только после первого сообщения инициатора."""
        return self._s.cks is not None

    def encrypt(self, text: bytes) -> bytes:
        s = self._s
        if s.cks is None:
            raise RuntimeError("первое сообщение отправляет инициатор")
        header = s.keys + s.pn.to_bytes(4, "big") + s.ns.to_bytes(4, "big")
        blob = header + _crypt(aead_encrypt, mac(s.cks, b"\x01"), text, header)
        s.cks = mac(s.cks, b"\x02")
        s.ns += 1
        return blob

    def decrypt(self, blob: bytes) -> bytes:
        """DecryptError не меняет состояние: следующее верное сообщение прочитается."""
        if len(blob) < OVERHEAD:
            raise DecryptError("сообщение короче заголовка")
        s = replace(self._s, skipped=dict(self._s.skipped))
        try:
            text = self._open(s, blob[:HEADER], blob[HEADER:])
        except (InvalidTag, ValueError) as exc:
            raise DecryptError("сообщение не расшифровано") from exc
        self._s = s
        return text

    @staticmethod
    def _open(s: _State, header: bytes, body: bytes) -> bytes:
        a, ek, ct = header[:32], header[32:32 + kem.EK], header[32 + kem.EK:KEYS]
        pn, n = int.from_bytes(header[KEYS:KEYS + 4], "big"), int.from_bytes(header[KEYS + 4:], "big")
        mk = s.skipped.pop((a, n), None)
        if mk is None:
            if a != s.peer:
                _skip(s, pn)
                s.rk, s.ckr = _kdf(s.rk, x25519_shared(s.a, a), kem.decaps(s.dk, ct), header[:KEYS] + s.ek)
                s.peer, s.nr = a, 0
                _send_step(s, a, ek)
            elif n < s.nr:
                raise DecryptError("сообщение уже прочитано")
            _skip(s, n)
            mk = mac(s.ckr, b"\x01")
            s.ckr = mac(s.ckr, b"\x02")
            s.nr = n + 1
        return _crypt(aead_decrypt, mk, body, header)
