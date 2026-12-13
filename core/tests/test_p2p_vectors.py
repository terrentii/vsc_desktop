"""Общий файл примеров для Python и Kotlin: vectors/p2p2.json.

`draws` — всё случайное в порядке обращения. Kotlin подставляет те же значения и должен
получить те же байты. Пересоздать: PYTHONPATH=src python tests/test_p2p_vectors.py
"""

import hashlib
import json
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from mys_crypto import _ristretto, kem, login, pqratchet
from mys_crypto.phrase import derive_channel, normalize
from mys_crypto.primitives import x25519_keypair_from_seed
from mys_crypto.words import WORDS

FILE = Path(__file__).parent / "vectors/p2p2.json"


def det(label: str, n: int = 32) -> bytes:
    return hashlib.shake_256(label.encode()).digest(n)


class Draws:
    def __init__(self, recorded=None):
        self.log = []
        self._left = None if recorded is None else iter(recorded)

    def take(self, name: str, make) -> list[bytes]:
        if self._left is None:
            values = make(f"{name}-{len(self.log)}")
        else:
            got, *hexes = next(self._left)
            assert got == name
            values = [bytes.fromhex(h) for h in hexes]
        self.log.append([name, *(v.hex() for v in values)])
        return values

    def __enter__(self):
        encaps, keypair = kem.encaps, kem.keypair

        def scalar():
            return self.take("scalar", lambda s: [det(s)[:31] + bytes([det(s)[31] & 15])])[0]

        self._stack = ExitStack()
        for target, name, fn in [
            (_ristretto, "scalar_random", scalar),
            (login.os, "urandom", lambda n: self.take("random", lambda s: [det(s, n)])[0]),
            (pqratchet, "generate_x25519_keypair",
             lambda: x25519_keypair_from_seed(self.take("x25519", lambda s: [det(s)])[0])),
            (kem, "keypair", lambda seed=None: keypair(seed or self.take("mlkem", lambda s: [det(s, 64)])[0])),
            (kem, "encaps", lambda ek: tuple(self.take("encaps", lambda s: list(encaps(ek))))),
        ]:
            self._stack.enter_context(patch.object(target, name, fn))
        return self

    def __exit__(self, *exc):
        return self._stack.__exit__(*exc)


def mem(m: login.Memory) -> list:
    return [rs and rs.hex() for rs in (m.rs1, m.rs2)]


def build(recorded=None) -> dict:
    # Что считается пробелом, задаёт Python: в Kotlin свой список, он должен совпасть
    out = {"words": hashlib.sha256("\n".join(WORDS).encode()).hexdigest(), "spaces": [n for n in range(0x10000) if chr(n).isspace()], "phrases": [], "logins": []}
    for p in ["тестовая фраза", "  Ёлка  МОСТ\tﬁ ", "correct horse battery staple"]:
        room, prs = derive_channel(p)
        out["phrases"].append({"phrase": p, "normalized": normalize(p).hex(), "room_id": room.hex(), "prs": prs.hex()})

    prs, rs, other = det("prs"), det("rs"), det("other")
    for n, (mi, mr) in enumerate([
        (login.Memory(), login.Memory()),
        (login.Memory(rs), login.Memory(rs)),
        (login.Memory(other, rs), login.Memory(rs, det("old"))),
        (login.Memory(other), login.Memory()),
    ]):
        with Draws(recorded and recorded["logins"][n]["draws"]) as d:
            i = login.Initiator(prs, mi)
            r = login.Responder(prs, i.hs1, mr)
            hs3, ri = i.finish(r.hs2)
            rr = r.finish(hs3)
        assert ri.root == rr.root
        out["logins"].append({
            "prs": prs.hex(), "memory_i": mem(mi), "memory_r": mem(mr), "draws": d.log,
            "hs1": i.hs1.hex(), "hs2": r.hs2.hex(), "hs3": hs3.hex(),
            "peer_i": ri.peer.value, "peer_r": rr.peer.value,
            "new_memory_i": mem(ri.memory), "new_memory_r": mem(rr.memory),
            "root": ri.root.hex(), "x_seed": ri.x_seed.hex(), "m_seed": ri.m_seed.hex(), "near": ri.near.hex()})

    with Draws(recorded and recorded["ratchet"]["draws"]) as d:
        seeds = det("root"), det("x-seed"), det("m-seed", 64)
        sides = {"i": pqratchet.Ratchet(*seeds, True), "r": pqratchet.Ratchet(*seeds, False)}
        steps = ["i", 0, "r", 1, "i", "i", 3, "r", 4, "i", 2, 5]  # буква — кто пишет, число — какое читают
        sent = []
        for step in steps:
            if isinstance(step, str):
                text = f"сообщение {len(sent)}".encode() if sent else b""
                sent.append({"from": step, "text": text.hex(), "blob": sides[step].encrypt(text).hex()})
            else:
                m = sent[step]
                to = "r" if m["from"] == "i" else "i"
                assert sides[to].decrypt(bytes.fromhex(m["blob"])).hex() == m["text"]
    out["ratchet"] = {"root": seeds[0].hex(), "x_seed": seeds[1].hex(), "m_seed": seeds[2].hex(),
                      "draws": d.log, "steps": steps, "messages": sent}
    return out


def test_vectors_unchanged():
    saved = json.loads(FILE.read_text())
    assert build(saved) == saved


if __name__ == "__main__":
    FILE.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n")
