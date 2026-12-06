"""Authenticate one payment outpoint against an active header already trusted by its recipient."""

from collections.abc import Callable, Mapping

from fourthgraph.bsv.transaction import Outpoint, Transaction

from regtest import verify_inclusion


def verify_lineage_inclusion(raw_tx: bytes, expected: Outpoint, evidence: Mapping,
                             active_header: Callable[[int], str | None]) -> Transaction:
    """Return the exact parsed payment after verifying inclusion, separately from its script and spend state.

    ``active_header`` supplies the displayed block hash at a height from the
    caller's locally trusted, validated active chain. The packet supplies the
    raw header and Merkle branch for that hash.
    """
    if type(raw_tx) is not bytes:
        raise ValueError("expected raw transaction bytes")
    # A 64-byte preimage can also be two internal Merkle children. A ColorRoot
    # payment or issuance with its sponsor input always exceeds this length.
    if len(raw_tx) == 64:
        raise ValueError("ambiguous 64-byte transaction in a Merkle branch")
    tx = Transaction.parse(raw_tx)
    if (type(expected.txid) is not bytes or tx.txid_wire() != expected.txid
            or type(expected.vout) is not int or not 0 <= expected.vout < len(tx.outputs)):
        raise ValueError("included transaction does not match the expected outpoint")

    if not isinstance(evidence, Mapping):
        raise ValueError("expected an inclusion evidence record")
    height = evidence.get("height")
    if type(height) is not int or not 0 <= height <= 0xffffffff:
        raise ValueError("invalid inclusion height")
    width, siblings = evidence.get("leaf_count"), evidence.get("siblings")
    if (type(width) is not int or not 1 <= width <= 0xffffffff
            or not isinstance(siblings, (list, tuple)) or len(siblings) != (width - 1).bit_length()
            or any(type(item) is not str or len(item) != 64 for item in siblings)):
        raise ValueError("invalid inclusion Merkle branch encoding")
    header = evidence.get("header")
    if type(header) is not str or len(header) != 160:
        raise ValueError("invalid inclusion block header encoding")

    trusted_hash = active_header(height)
    if type(trusted_hash) is not str or evidence.get("block_hash") != trusted_hash:
        raise ValueError("inclusion block is not in the locally trusted active chain")
    verify_inclusion(tx, {"header": header, "block_hash": trusted_hash, "txid": evidence.get("txid"),
                          "index": evidence.get("index"), "leaf_count": width, "siblings": tuple(siblings)})
    return tx
