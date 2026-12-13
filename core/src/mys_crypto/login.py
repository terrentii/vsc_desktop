"""Вход по общей фразе: CPace вместе с ML-KEM-768 и память о собеседнике.

Формат и обоснование: docs/protocol-v2.md, разделы 5 и 6. Модели: docs/proofs/.
Здесь только вычисления над байтами, сеть в mys_decentralized.
"""

import hashlib
import hmac
import os
from dataclasses import dataclass, field
from enum import Enum

from . import _ristretto, kem
from .primitives import hkdf

VERSION = b"\x02"
HS1 = 1 + 32 + kem.EK + 16 + 16
HS2 = 1 + 32 + kem.CT + 16 + 32
HS3 = 32


class LoginError(Exception):
    """Другая фраза, повреждённое сообщение или вмешательство: причину узнать нельзя."""


class Peer(Enum):
    NEW = "new"          # раньше ни с кем не связывались
    SAME = "same"        # тот же, что в прошлый раз
    CHANGED = "changed"  # фраза верна, но общего прошлого нет: спросить человека


@dataclass(frozen=True)
class Memory:
    """Секреты двух последних входов. Второй нужен, если связь оборвалась перед HS3."""

    rs1: bytes | None = None
    rs2: bytes | None = None

    def secrets(self) -> list[bytes]:
        return [rs for rs in (self.rs1, self.rs2) if rs]


@dataclass(frozen=True)
class LoginResult:
    peer: Peer
    memory: Memory  # при Peer.CHANGED сохранять только с согласия человека
    root: bytes = field(repr=False)
    x_seed: bytes = field(repr=False)
    m_seed: bytes = field(repr=False)
    near: bytes = field(repr=False)


def lv(x: bytes) -> bytes:
    return len(x).to_bytes(2, "big") + x


def _hash(*parts: bytes) -> bytes:
    return hashlib.sha512(b"".join(map(lv, parts))).digest()


def mac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def _point(prs: bytes, y: bytes) -> bytes:
    return _ristretto.scalarmult(y, _ristretto.from_hash(_hash(b"mys2-cpace-gen", prs)))


def _shared(y: bytes, peer: bytes) -> bytes:
    try:
        return _ristretto.scalarmult(y, peer)
    except _ristretto.RistrettoError as exc:
        raise LoginError("неверная точка") from exc


def _tag_i(rs: bytes, yi: bytes) -> bytes:
    return mac(rs, b"mys2-memory-i" + yi)[:16]


def _tag_r(rs: bytes, yi: bytes, yr: bytes) -> bytes:
    return mac(rs, b"mys2-memory-r" + yi + yr)[:16]


class _Keys:
    def __init__(self, hs1: bytes, hs2_open: bytes, yi: bytes, yr: bytes, k: bytes,
                 ss: bytes, rs: bytes | None, prs: bytes):
        th = _hash(b"mys-p2p-2", hs1, hs2_open)
        isk = _hash(b"mys2-cpace-isk", yi, yr, k)
        self._master = hkdf(lv(isk) + lv(ss) + lv(rs or b"") + lv(prs), 32, th, b"mys2-master")
        self.mac_r = mac(self._out("confirm-r"), th)
        self.mac_i = mac(self._out("confirm-i"), th + self.mac_r)

    def _out(self, label: str, n: int = 32) -> bytes:
        return hkdf(self._master, n, b"", b"mys2-" + label.encode())

    def result(self, before: Memory, rs: bytes | None) -> LoginResult:
        peer = Peer.SAME if rs else Peer.CHANGED if before.secrets() else Peer.NEW
        return LoginResult(peer, Memory(self._out("memory"), rs), self._out("root"),
                           self._out("ratchet-x25519"), self._out("ratchet-mlkem", 64), self._out("near"))


class Initiator:
    def __init__(self, prs: bytes, memory: Memory = Memory(), *, y: bytes | None = None, seed: bytes | None = None):
        self._prs, self._memory = prs, memory
        self._y = y or _ristretto.scalar_random()
        self.point = _point(prs, self._y)
        self._dk, ek = kem.keypair(seed)
        ids = [_tag_i(rs, self.point) if rs else os.urandom(16) for rs in (memory.rs1, memory.rs2)]
        self.hs1 = VERSION + self.point + ek + b"".join(ids)

    def finish(self, hs2: bytes) -> tuple[bytes, LoginResult]:
        """HS2 → (HS3, итог)."""
        if len(hs2) != HS2 or hs2[:1] != VERSION:
            raise LoginError("неверный HS2")
        yr, ct, tag, mac_r = hs2[1:33], hs2[33:33 + kem.CT], hs2[-48:-32], hs2[-32:]
        rs = next((rs for rs in self._memory.secrets()
                   if hmac.compare_digest(tag, _tag_r(rs, self.point, yr))), None)
        keys = _Keys(self.hs1, hs2[:-32], self.point, yr, _shared(self._y, yr),
                     kem.decaps(self._dk, ct), rs, self._prs)
        if not hmac.compare_digest(mac_r, keys.mac_r):
            raise LoginError("подтверждение не сошлось")
        return keys.mac_i, keys.result(self._memory, rs)


class Responder:
    def __init__(self, prs: bytes, hs1: bytes, memory: Memory = Memory(), own: set[bytes] | frozenset = frozenset(),
                 *, y: bytes | None = None):
        """own — точки незаконченных входов этого же устройства: с самим собой не связываемся."""
        if len(hs1) != HS1 or hs1[:1] != VERSION:
            raise LoginError("неверный HS1")
        yi, ek, ids = hs1[1:33], hs1[33:33 + kem.EK], (hs1[-32:-16], hs1[-16:])
        if yi in own:
            raise LoginError("это же устройство")
        y = y or _ristretto.scalar_random()
        yr = _point(prs, y)
        k = _shared(y, yi)
        try:
            ss, ct = kem.encaps(ek)
        except ValueError as exc:
            raise LoginError("неверный ключ ML-KEM") from exc
        self._memory = memory
        self._rs = next((rs for rs in memory.secrets()
                         if any(hmac.compare_digest(i, _tag_i(rs, yi)) for i in ids)), None)
        tag = _tag_r(self._rs, yi, yr) if self._rs else os.urandom(16)
        hs2 = VERSION + yr + ct + tag
        self._keys = _Keys(hs1, hs2, yi, yr, k, ss, self._rs, prs)
        self.hs2 = hs2 + self._keys.mac_r

    def finish(self, hs3: bytes) -> LoginResult:
        if not hmac.compare_digest(hs3, self._keys.mac_i):
            raise LoginError("подтверждение не сошлось")
        return self._keys.result(self._memory, self._rs)
