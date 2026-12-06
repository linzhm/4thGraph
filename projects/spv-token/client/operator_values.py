"""Operator input encodings, file I/O and managed funding primitives."""

from hashlib import new, sha256
import json
import sys

from mint_events import compressed_key
from shared.script import asm, push


MAX_UINT32 = (1 << 32) - 1
FEE_FROM_TOKEN_SATS = 100


def read(path):
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def write(path, value):
    text = json.dumps(value, indent=2, sort_keys=True) + "\n"
    if path is None:
        sys.stdout.write(text)
    else:
        with path.open("x", encoding="utf-8") as output:
            output.write(text)


def wire(value, size=None):
    if not isinstance(value, str) or any(c not in "0123456789abcdefABCDEF" for c in value):
        raise ValueError("expected hexadecimal data")
    result = bytes.fromhex(value)
    if size is not None and len(result) != size:
        raise ValueError(f"expected {size} bytes of hexadecimal data")
    return result


def integer(value, *, minimum=0, maximum=(1 << 64) - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"expected an integer between {minimum} and {maximum}")
    return value


def public_key(value):
    return compressed_key(wire(value, 33))


def parse_outpoint(value):
    if not isinstance(value, str):
        raise ValueError("expected a txid:vout outpoint")
    txid, _, index = value.partition(":")
    if not index.isascii() or not index.isdecimal() or len(index) > 10:
        raise ValueError("expected a txid:vout outpoint")
    return wire(txid, 32)[::-1], integer(int(index), maximum=MAX_UINT32)


def p2pkh(owner):
    owner_hash = new("ripemd160", sha256(owner).digest()).digest()
    return asm("OP_DUP OP_HASH160") + push(owner_hash) + asm("OP_EQUALVERIFY OP_CHECKSIG")


def fee_at_floor(size, *rates):
    observed = [rate for rate in rates if rate is not None]
    return (max(observed) * size + 999) // 1_000 if observed else None
