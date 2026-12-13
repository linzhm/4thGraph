"""Check ordered BSV block contents against selected headers and trusted counts."""

from argparse import ArgumentParser
from functools import wraps
from inspect import signature
import json
import os
from pathlib import Path
import subprocess
import sys

from yns_fourthgraph import FOURTHGRAPH_REVISION, _backend, _fields, _hex, _integer
from yns_namespace import approved_session


REQUEST_SCHEMA = "yns.bsv-coverage-request/1"
RECEIPT_SCHEMA = "yns.bsv-coverage/1"
HEADER_BYTES = 80
MAX_VOUT = 0xFFFFFFFF
MAX_COMPACT_SIZE = 0xFFFFFFFFFFFFFFFF
COINBASE_PREVOUT = (bytes(32), MAX_VOUT)


def _checkout_operation(function):
    """Keep the checkout approved for a complete public operation."""
    parameters = signature(function)
    @wraps(function)
    def call(*args, **kwargs):
        checkout = parameters.bind(*args, **kwargs).arguments["checkout"]
        with approved_session(checkout):
            return function(*args, **kwargs)
    return call


def _retained_operation(function):
    """Recheck the checkout before and after use of a retained backend."""
    @wraps(function)
    def call(self, *args, **kwargs):
        with approved_session(self._checkout):
            return function(self, *args, **kwargs)
    return call


def _hash_bytes(name, value):
    raw = _hex(name, value)
    if len(raw) != 32:
        raise ValueError(f"{name} must be a 32-byte hash")
    return raw[::-1]


def _merkle_root(leaves, hash_pair):
    if not leaves:
        raise ValueError("block must contain transactions")
    if len(set(leaves)) != len(leaves):
        raise ValueError("duplicate transaction ID in block")
    nodes = leaves
    while len(nodes) > 1:
        # An explicit equal pair is ambiguous with a duplicate-last padding node.
        if any(nodes[i] == nodes[i + 1] for i in range(0, len(nodes) - 1, 2)):
            raise ValueError("mutated Merkle tree")
        if len(nodes) % 2:
            nodes = nodes + [nodes[-1]]
        nodes = [hash_pair(nodes[i] + nodes[i + 1]) for i in range(0, len(nodes), 2)]
    return nodes[0]


def _tracked_outpoints(values):
    if not isinstance(values, list):
        raise ValueError("tracked_outpoints must be an array")
    outpoints = set()
    for item in values:
        _fields("outpoint", item, ("txid", "vout"))
        txid = _hash_bytes("outpoint txid", item["txid"])
        vout = _integer("outpoint vout", item["vout"], MAX_VOUT)
        key = (txid, vout)
        if key == COINBASE_PREVOUT:
            raise ValueError("cannot track the coinbase null outpoint")
        if key in outpoints:
            raise ValueError("duplicate tracked outpoint")
        outpoints.add(key)
    return outpoints


def _trusted_transaction_counts(values):
    if not isinstance(values, dict):
        raise ValueError("transaction_counts must be an object keyed by block hash")
    counts = {}
    for display_hash, count in values.items():
        block_hash = _hash_bytes("transaction count block hash", display_hash)
        count = _integer("transaction count", count, MAX_COMPACT_SIZE)
        if count == 0:
            raise ValueError("transaction count must be positive")
        if block_hash in counts:
            raise ValueError("duplicate block hash in transaction_counts")
        counts[block_hash] = count
    return counts


def _selected_headers(blocks, anchor, target, hash256):
    if not isinstance(blocks, list):
        raise ValueError("blocks must be an array")
    if len(blocks) > 1 and anchor is None:
        raise ValueError("a multi-block range requires an independently selected anchor")
    if not blocks and (anchor is None or anchor != target):
        raise ValueError("an empty range requires the target to equal the anchor")

    headers = []
    previous = anchor
    for block in blocks:
        _fields("block", block, ("header_hex", "transactions"))
        header = _hex("block header", block["header_hex"])
        if len(header) != HEADER_BYTES:
            raise ValueError("expected an 80-byte BSV block header")
        if previous is not None and header[4:36] != previous:
            raise ValueError("block headers do not connect to the anchor in order")
        block_hash = hash256(header)
        headers.append((header, block_hash))
        previous = block_hash
    if previous != target:
        raise ValueError("block range does not match the independently selected target")
    return headers


@_checkout_operation
def verify_coverage(spec, checkout, *, target, transaction_counts, anchor=None):
    """Verify a full transaction vector and report spends visible in the range.

    The calling index selects the endpoints and independently authenticates
    the transaction count for each block before accepting provider data.
    Bitcoin headers commit the Merkle root. The caller's counts fix the tree
    shape. Chain selection, confirmation policy, consensus validation and
    qualification of successors belong to the calling index.
    """
    tx_api, _ = _backend(checkout)
    return _verify_coverage(spec, tx_api, target=target, transaction_counts=transaction_counts, anchor=anchor)


def _transaction_spends(raw_transactions, block_hash, tx_api, outpoints, include_all_spends, *, parsed=None):
    txids, spends = [], []
    for tx_index, raw in enumerate(raw_transactions):
        try:
            raw_tx = _hex("transaction", raw)
            transaction = tx_api.Transaction.parse(raw_tx)
            if not transaction.inputs or not transaction.outputs:
                raise ValueError("expected at least one input and one output")
        except ValueError as error:
            raise ValueError(f"block {block_hash}, transaction {tx_index}: {error}") from error
        txid = tx_api.hash256(raw_tx)
        txids.append(txid)
        if parsed is not None:
            parsed.append((txid, transaction))
        for input_index, txin in enumerate(transaction.inputs):
            prevout = (txin.txid, txin.vout)
            if prevout in outpoints or (include_all_spends and prevout != COINBASE_PREVOUT):
                spends.append({
                    "outpoint": {"txid": txin.txid[::-1].hex(), "vout": txin.vout},
                    "block_hash": block_hash,
                    "transaction_index": tx_index,
                    "spending_txid": txid[::-1].hex(),
                    "input_index": input_index,
                })
    return txids, spends


def _verify_coverage(spec, tx_api, *, target, transaction_counts, anchor, include_all_spends=False, on_block=None):
    _fields("coverage request", spec, ("schema", "blocks", "tracked_outpoints"))
    if spec["schema"] != REQUEST_SCHEMA:
        raise ValueError(f"expected a {REQUEST_SCHEMA} request")
    target = _hash_bytes("target block hash", target)
    anchor = None if anchor is None else _hash_bytes("anchor block hash", anchor)
    counts = _trusted_transaction_counts(transaction_counts)
    outpoints = _tracked_outpoints(spec["tracked_outpoints"])
    headers = _selected_headers(spec["blocks"], anchor, target, tx_api.hash256)
    covered = []
    spends = []
    for block, (header, block_hash) in zip(spec["blocks"], headers, strict=True):
        raw_transactions = block["transactions"]
        if not isinstance(raw_transactions, list):
            raise ValueError("block transactions must be an ordered array")
        display_hash = block_hash[::-1].hex()
        if block_hash not in counts:
            raise ValueError(f"block {display_hash} has no independently authenticated transaction count")
        if len(raw_transactions) != counts[block_hash]:
            raise ValueError(f"block {display_hash} transaction count mismatch")
        parsed = [] if on_block is not None else None
        txids, block_spends = _transaction_spends(raw_transactions, display_hash, tx_api, outpoints, include_all_spends,
                                                parsed=parsed)
        if _merkle_root(txids, tx_api.hash256) != header[36:68]:
            raise ValueError(f"block {display_hash} transaction Merkle root mismatch")
        if on_block is not None:
            on_block(display_hash, parsed)
        spends.extend(block_spends)
        covered.append({
            "block_hash": display_hash,
            "previous_block_hash": header[4:36][::-1].hex(),
            "transaction_count": len(txids),
        })
    return {
        "schema": RECEIPT_SCHEMA,
        "scope": "selected-header-and-count-transaction-coverage",
        "fourthgraph_revision": FOURTHGRAPH_REVISION,
        "anchor": None if anchor is None else anchor[::-1].hex(),
        "target": target[::-1].hex(),
        "blocks": covered,
        "spends": spends,
    }


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("request", help="JSON request file, or '-' to read stdin")
    parser.add_argument("--fourthgraph", default=os.environ.get("YNS_4THGRAPH_CHECKOUT"))
    parser.add_argument("--target", required=True, help="independently selected target hash")
    parser.add_argument("--anchor", help="independently verified predecessor of the first block")
    parser.add_argument(
        "--transaction-counts", required=True, type=Path, metavar="COUNTS.json",
        help="JSON file mapping block hashes to independently authenticated transaction counts",
    )
    args = parser.parse_args(argv)
    if not args.fourthgraph:
        parser.error("supply --fourthgraph or YNS_4THGRAPH_CHECKOUT")
    try:
        request = sys.stdin.read() if args.request == "-" else Path(args.request).read_text(encoding="utf-8")
        counts = json.loads(args.transaction_counts.read_text(encoding="utf-8"))
        receipt = verify_coverage(
            json.loads(request), args.fourthgraph, target=args.target,
            transaction_counts=counts, anchor=args.anchor,
        )
    except (ImportError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
