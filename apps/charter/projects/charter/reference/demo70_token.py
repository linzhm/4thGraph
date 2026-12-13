"""Demo-70 Token state and Script encodings shared by the host adapters."""

from dataclasses import dataclass
from hashlib import sha256

from mint_events import compressed_key
from shared.script import OPS, asm, push


MANAGED_STATE = "owner33-signed-magnitude-units-v1"
ACTIVE_STATE = "owner33-unsigned-units-v1"
BURN_DOMAIN = b"4thGraph/demo70/burn/v1\0"
SEPARATOR = asm("OP_CODESEPARATOR")


@dataclass(frozen=True)
class TokenState:
    owner: bytes
    units: int
    frozen: bool | None


def decode_state(script: bytes, code_hash: bytes, *, managed: bool, active_only: bool = False) -> TokenState:
    """Check the pinned lock suffix and decode its prefixed Token state."""
    if (len(script) <= 36 or script[0] != 34 or script[35] != OPS["OP_CODESEPARATOR"]
            or sha256(script[36:]).digest() != code_hash):
        raise ValueError("output does not carry the pinned token Script")
    owner = compressed_key(script[1:34])
    units = script[34] & 0x7f if managed else script[34]
    maximum = 70 if managed or active_only else 255
    if not 1 <= units <= maximum:
        raise ValueError(f"expected an integer between 1 and {maximum}")
    return TokenState(owner, units, bool(script[34] & 0x80) if managed else None)


def successor_script(code: bytes, owner: bytes, units: int, *, frozen: bool = False) -> bytes:
    """Serialize a successor with the same lock code from the selected policy."""
    return push(owner + bytes([units | (0x80 if frozen else 0)])) + SEPARATOR + code


def burn_record(policy_digest: bytes, units: int) -> bytes:
    return asm("OP_0 OP_RETURN") + push(BURN_DOMAIN + policy_digest + bytes([units]))
