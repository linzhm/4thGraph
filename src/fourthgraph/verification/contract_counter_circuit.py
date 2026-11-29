"""Experimental R1CS for the documented, single-transition counter.

This proves the accepted relation over supplied public values; rejected Forth
calls have no satisfying witness. The digest is a
bounded public input, not an authenticated transaction, and this module has no
on-chain verifier, proving setup, signer, or transaction-binding implementation.
"""

from hashlib import sha256

from fourthgraph.verification.circuit_backend import BIT_DECOMPOSITION
from fourthgraph.workflow.contract_counter import _matches_contract


def digest_limbs(digest):
    """Split raw 32-byte digest into two unsigned little-endian 128-bit limbs."""
    if not isinstance(digest, bytes) or len(digest) != 32:
        raise ValueError("expected a 32-byte digest")
    return tuple(int.from_bytes(digest[offset:offset + 16], "little") for offset in (0, 16))


def circuit_source(contract):
    """Generate the circuit only for the exact supported bound Forth word."""
    _matches_contract(contract)
    return (BIT_DECOMPOSITION + """
template Counter() {
    signal input current;
    signal input bindLo;
    signal input bindHi;
    signal output next;
    signal output accepted;

    component currentBits = Bits(32);
    currentBits.value <== current;
    component lowBits = Bits(128);
    lowBits.value <== bindLo;
    component highBits = Bits(128);
    highBits.value <== bindHi;

    component comparison = Bits(33);
    comparison.value <== current + 4294967296 - 100;
    accepted <== 1 - comparison.high;
    accepted === 1;
    next <== current + accepted;
}

component main {public [current, bindLo, bindHi]} = Counter();
""").encode("utf-8")


def describe(contract):
    """Return a diagnostic rather than advertising a deployable backend."""
    source = circuit_source(contract)
    return {
        "status": "experimental-circuit-only",
        "candidate_eligible": False,
        "reason": "No on-chain verifier, holder authorization, or authenticated transaction binding",
        "relation_scope": "Accepted outputs only; rejected Forth calls have no satisfying witness",
        "public_signals": ["next", "accepted", "current", "bindLo", "bindHi"],
        "binding_encoding": "raw digest split into two little-endian 128-bit limbs",
        "source_sha256": sha256(source).hexdigest(),
    }
