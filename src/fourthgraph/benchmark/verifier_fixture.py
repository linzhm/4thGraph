"""Common synthetic spend for offline verifier comparisons."""

from dataclasses import replace

from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Input, Output, Transaction, compact

PREVOUT_VALUE = 2_000_000
FEE_SAT_PER_KB = 500
UTXO_HEIGHT = 120
SPEND_HEIGHT = 121
CHRONICLE_HEIGHT = 200


def synthetic_spend(lock, *, max_unlock_bytes):
    """Return a parent and unsigned candidate shared by the matching and mismatched cases."""
    parent = Transaction((Input(b"\x01" * 32, 0),), (Output(PREVOUT_VALUE, lock),))
    candidate = Transaction((Input(parent.txid_wire(), 0),), (Output(PREVOUT_VALUE, b"\x51"),))
    signed_bytes = len(candidate.serialize()) - 1 + len(compact(max_unlock_bytes)) + max_unlock_bytes
    fee = (signed_bytes * FEE_SAT_PER_KB + 999) // 1000
    if fee >= PREVOUT_VALUE:
        raise ValueError("fixture budget cannot cover the spend")
    return parent, replace(candidate, outputs=(Output(PREVOUT_VALUE - fee, b"\x51"),))


def replay_request(parent, spend):
    """Use the existing complete-input replay request with the shared offline heights."""
    return {
        "schema": REQUEST_SCHEMA,
        "parents": [parent.serialize().hex()],
        "transaction_hex": spend.serialize().hex(),
        "utxo_heights": [UTXO_HEIGHT],
        "spend_height": SPEND_HEIGHT,
        "activation_height": CHRONICLE_HEIGHT,
    }
