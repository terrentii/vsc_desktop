import hashlib
import json
from pathlib import Path

from mys_crypto import kem

V = json.loads((Path(__file__).parent / "vectors/mlkem768.json").read_text())


def test_nist_keygen():
    for t in V["keygen"]:
        assert hashlib.sha256(kem.keypair(bytes.fromhex(t["seed"]))[1]).hexdigest() == t["ek_sha256"]


def test_wycheproof_decaps():
    for t in V["decaps"]:
        assert kem.decaps(bytes.fromhex(t["seed"]), bytes.fromhex(t["ct"])).hex() == t["ss"], t["comment"]
