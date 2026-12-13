"""ML-KEM-768. Закрытый ключ храним зерном из 64 байт, как в FIPS 203."""

import os

from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PrivateKey, MLKEM768PublicKey

SEED, EK, CT = 64, 1184, 1088


def keypair(seed: bytes | None = None) -> tuple[bytes, bytes]:
    """→ (зерно, открытый ключ)."""
    seed = seed or os.urandom(SEED)
    return seed, MLKEM768PrivateKey.from_seed_bytes(seed).public_key().public_bytes_raw()


def encaps(ek: bytes) -> tuple[bytes, bytes]:
    """→ (секрет, шифротекст). ValueError, если ключ неверный."""
    return MLKEM768PublicKey.from_public_bytes(ek).encapsulate()


def decaps(seed: bytes, ct: bytes) -> bytes:
    return MLKEM768PrivateKey.from_seed_bytes(seed).decapsulate(ct)
