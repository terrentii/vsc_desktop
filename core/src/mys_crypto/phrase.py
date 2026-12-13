"""Общая фраза канала → номер комнаты и секрет входа (docs/protocol-v2.md, раздел 4)."""

import secrets
import unicodedata

from .primitives import argon2id, hkdf
from .words import WORDS

MIN_OWN = 12  # знаков в фразе, которую человек придумал сам


def generate() -> str:
    """Восемь случайных слов, 85 бит."""
    return " ".join(secrets.choice(WORDS) for _ in range(8))


def normalize(phrase: str) -> bytes:
    text = unicodedata.normalize("NFKC", phrase).lower().replace("ё", "е")
    return " ".join(text.split()).encode("utf-8")


def derive_channel(phrase: str) -> tuple[bytes, bytes]:
    """→ (room_id, prs). Около 0,1 с на компьютере: не вызывать в потоке интерфейса."""
    seed = argon2id(normalize(phrase), b"mys-p2p-phrase-2", 32, 3, 64 * 1024, 1)
    return hkdf(seed, 32, b"", b"mys2-room-id"), hkdf(seed, 32, b"", b"mys2-prs")
