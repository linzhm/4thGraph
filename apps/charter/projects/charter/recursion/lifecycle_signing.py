"""Generate a P2PK unlock through a caller-provided signer."""

from shared.script import push
from shared.transaction import hash256, preimage_all


def approve(transaction, vin, previous, signer):
    digest = hash256(preimage_all(transaction, vin, previous.value, previous.script))
    return push(signer(digest) + b"\x41")
