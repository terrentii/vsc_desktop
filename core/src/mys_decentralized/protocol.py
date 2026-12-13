"""Wire-протокол: фрейминг, сериализация сообщений.

Чистые байты — ни сокетов, ни крипто-склейки: сеть
оперирует непрозрачными кадрами. Сервер видит только ``room_id`` и
непрозрачный payload; фраза и открытый текст сюда не попадают.

Кадр: ``u8 type | u8 flags | u32 length | payload`` (big-endian).
"""

import hashlib
import unicodedata
from dataclasses import dataclass, field
from enum import IntEnum

from mys_crypto.primitives import hkdf

from .errors import TransportError

Candidate = tuple[str, int]

_HEADER = 6  # u8 type + u8 flags + u32 length


def legacy_room_id(phrase: str) -> bytes:
    """Номер комнаты версии 1: по нему узнаём старый канал, когда фразу ввели заново."""
    norm = unicodedata.normalize("NFKC", phrase).strip().encode("utf-8")
    seed = hashlib.blake2b(norm, digest_size=32, person=b"mys-phrase").digest()
    return hkdf(seed, 32, b"", b"mys-room-id")


# Типы сообщений

class MsgType(IntEnum):
    HELLO = 1       # клиент → сервер: вход в комнату
    PAIR = 2        # сервер → клиент: роль и кандидаты пира
    PUNCH = 3       # клиент↔клиент: hole-punch проба
    PUNCH_ACK = 4   # клиент↔клиент: подтверждение прямого пути
    RELAY = 5       # клиент↔сервер↔клиент: ретрансляция непрозрачного payload
    # 6 и 7 занимал вход версии 1
    DATA = 8        # сообщение mys_crypto.pqratchet
    PEER_LEFT = 9   # сервер → клиент: второй участник комнаты отключился
    HS1 = 10        # вход версии 2, см. mys_crypto.login
    HS2 = 11
    HS3 = 12


class Role(IntEnum):
    INITIATOR = 0   # первый в комнате: начинает вход
    RESPONDER = 1   # второй в комнате


# Фрейминг

def encode_frame(mtype: MsgType, payload: bytes, flags: int = 0) -> bytes:
    return bytes([int(mtype), flags & 0xFF]) + len(payload).to_bytes(4, "big") + payload


def decode_frame(buf: bytes | bytearray) -> tuple[MsgType, int, bytes, int]:
    """Разобрать один кадр из начала ``buf``.

    Возвращает ``(type, flags, payload, consumed)``; ``consumed`` — сколько байт
    занял кадр (хвост после него — следующий кадр в потоке). Бросает
    ``TransportError`` на усечённом заголовке/неполном payload.
    """
    if len(buf) < _HEADER:
        raise TransportError("усечённый заголовок кадра")
    raw_type = buf[0]
    flags = buf[1]
    length = int.from_bytes(buf[2:6], "big")
    end = _HEADER + length
    if len(buf) < end:
        raise TransportError("неполный payload кадра")
    try:
        mtype = MsgType(raw_type)
    except ValueError as exc:
        raise TransportError(f"неизвестный тип кадра {raw_type}") from exc
    return mtype, flags, bytes(buf[_HEADER:end]), end


# Сериализация полей

def _put_var(buf: bytearray, chunk: bytes) -> None:
    buf += len(chunk).to_bytes(2, "big")
    buf += chunk


def _get_var(mv: memoryview, pos: int) -> tuple[bytes, int]:
    if pos + 2 > len(mv):
        raise TransportError("усечённое поле переменной длины")
    n = int.from_bytes(mv[pos:pos + 2], "big")
    pos += 2
    if pos + n > len(mv):
        raise TransportError("поле переменной длины выходит за payload")
    return bytes(mv[pos:pos + n]), pos + n


def _put_candidates(buf: bytearray, candidates: list[Candidate]) -> None:
    buf += len(candidates).to_bytes(1, "big")
    for host, port in candidates:
        _put_var(buf, host.encode("utf-8"))
        buf += port.to_bytes(2, "big")


def _get_candidates(mv: memoryview, pos: int) -> tuple[list[Candidate], int]:
    if pos + 1 > len(mv):
        raise TransportError("усечённый список кандидатов")
    count = mv[pos]
    pos += 1
    out: list[Candidate] = []
    for _ in range(count):
        host, pos = _get_var(mv, pos)
        if pos + 2 > len(mv):
            raise TransportError("усечённый порт кандидата")
        port = int.from_bytes(mv[pos:pos + 2], "big")
        pos += 2
        out.append((host.decode("utf-8"), port))
    return out, pos


# Сообщения

@dataclass
class Hello:
    room_id: bytes
    candidates: list[Candidate] = field(default_factory=list)

    TYPE = MsgType.HELLO

    def payload(self) -> bytes:
        buf = bytearray()
        _put_var(buf, self.room_id)
        _put_candidates(buf, self.candidates)
        return bytes(buf)

    @classmethod
    def parse(cls, payload: bytes) -> "Hello":
        mv = memoryview(payload)
        room_id, pos = _get_var(mv, 0)
        candidates, _ = _get_candidates(mv, pos)
        return cls(room_id=room_id, candidates=candidates)


@dataclass
class Pair:
    role: Role
    peer_candidates: list[Candidate] = field(default_factory=list)

    TYPE = MsgType.PAIR

    def payload(self) -> bytes:
        buf = bytearray([int(self.role)])
        _put_candidates(buf, self.peer_candidates)
        return bytes(buf)

    @classmethod
    def parse(cls, payload: bytes) -> "Pair":
        if not payload:
            raise TransportError("пустой PAIR")
        role = Role(payload[0])
        candidates, _ = _get_candidates(memoryview(payload), 1)
        return cls(role=role, peer_candidates=candidates)


@dataclass
class Data:
    sealed: bytes

    TYPE = MsgType.DATA

    def payload(self) -> bytes:
        return self.sealed

    @classmethod
    def parse(cls, payload: bytes) -> "Data":
        return cls(sealed=payload)


@dataclass
class _Handshake:
    body: bytes

    def payload(self) -> bytes:
        return self.body

    @classmethod
    def parse(cls, payload: bytes):
        return cls(payload)


class Hs1(_Handshake):
    TYPE = MsgType.HS1


class Hs2(_Handshake):
    TYPE = MsgType.HS2


class Hs3(_Handshake):
    TYPE = MsgType.HS3


class Relay:
    """Ретранслируемый непрозрачный payload. Не dataclass: имя поля совпало бы с
    методом ``payload()``."""

    TYPE = MsgType.RELAY

    def __init__(self, payload: bytes):
        self.payload_bytes = payload

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Relay) and other.payload_bytes == self.payload_bytes

    def __repr__(self) -> str:
        return f"Relay(payload={self.payload_bytes!r})"

    def payload(self) -> bytes:
        return self.payload_bytes

    @classmethod
    def parse(cls, payload: bytes) -> "Relay":
        return cls(payload=payload)


@dataclass
class Punch:
    TYPE = MsgType.PUNCH

    def payload(self) -> bytes:
        return b""

    @classmethod
    def parse(cls, payload: bytes) -> "Punch":
        return cls()


@dataclass
class PunchAck:
    TYPE = MsgType.PUNCH_ACK

    def payload(self) -> bytes:
        return b""

    @classmethod
    def parse(cls, payload: bytes) -> "PunchAck":
        return cls()


@dataclass
class PeerLeft:
    """Сервер → оставшемуся участнику: второй пир покинул комнату.

    Только на relay-пути (тот же WS до сервера, на котором ходят RELAY-кадры);
    сервер не парсит и не хранит ничего о содержимом — лишь факт членства в
    комнате, который он и так знает (кто вошёл/вышел), поэтому это не новая
    утечка метаданных."""

    TYPE = MsgType.PEER_LEFT

    def payload(self) -> bytes:
        return b""

    @classmethod
    def parse(cls, payload: bytes) -> "PeerLeft":
        return cls()


Message = Hello | Pair | Data | Relay | Punch | PunchAck | PeerLeft | Hs1 | Hs2 | Hs3

_PARSERS: dict[MsgType, type] = {
    MsgType.HELLO: Hello,
    MsgType.PAIR: Pair,
    MsgType.DATA: Data,
    MsgType.RELAY: Relay,
    MsgType.PUNCH: Punch,
    MsgType.PUNCH_ACK: PunchAck,
    MsgType.PEER_LEFT: PeerLeft,
    MsgType.HS1: Hs1,
    MsgType.HS2: Hs2,
    MsgType.HS3: Hs3,
}


def encode_message(msg: Message) -> bytes:
    return encode_frame(msg.TYPE, msg.payload())


def decode_message(buf: bytes | bytearray) -> tuple[Message, int]:
    """Разобрать один кадр и десериализовать его в типизированное сообщение."""
    mtype, _flags, payload, consumed = decode_frame(buf)
    cls = _PARSERS.get(mtype)
    if cls is None:  # pragma: no cover - decode_frame уже отверг неизвестный тип
        raise TransportError(f"нет парсера для типа {mtype}")
    return cls.parse(payload), consumed
