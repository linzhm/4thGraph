"""Share already proved transaction bytes with complete block coverage."""

from base64 import b64decode, b64encode
from hashlib import sha256

MAX_CONTEXT_BYTES = 1024 * 1024
MAX_DELEGATION_CONTEXT_BYTES = 2 * MAX_CONTEXT_BYTES


def encode_bytes(raw):
    return b64encode(raw).decode("ascii")


def decode_bytes(value, *, max_bytes=MAX_CONTEXT_BYTES):
    if type(value) is not str or not value or len(value) > max_bytes:
        raise ValueError("expected bounded base64 data")
    raw = b64decode(value, validate=True)
    if encode_bytes(raw) != value:
        raise ValueError("noncanonical base64 data")
    return raw


def _display_hash(raw):
    return sha256(sha256(raw).digest()).digest()[::-1].hex()


def _positions(verified_events):
    return {(event["block_hash"], event["position"]): bytes.fromhex(event["transaction_hex"])
            for event in verified_events}


def _blocks(blocks):
    if type(blocks) is not list:
        raise ValueError("expected complete ordered coverage blocks")
    for block in blocks:
        if (type(block) is not dict or set(block) != {"header_hex", "transactions"}
                or type(block["header_hex"]) is not str or len(block["header_hex"]) != 160
                or type(block["transactions"]) is not list):
            raise ValueError("invalid coverage block")
        raw = bytes.fromhex(block["header_hex"])
        if raw.hex() != block["header_hex"]:
            raise ValueError("invalid coverage header")
        yield block, _display_hash(raw)


def compact_coverage(blocks, verified_events):
    known = _positions(verified_events)
    compact = []
    for block, block_hash in _blocks(blocks):
        entries = []
        for index, data in enumerate(block["transactions"]):
            raw = bytes.fromhex(data)
            if raw.hex() != data:
                raise ValueError("noncanonical coverage transaction")
            if known.get((block_hash, index)) == raw:
                entries.append({"txid_ref": _display_hash(raw)})
            else:
                entries.append(encode_bytes(raw))
        compact.append({"header_hex": block["header_hex"], "transactions": entries})
    return compact


def expand_coverage(blocks, verified_events):
    """Rebuild inputs before the usual complete-block verification."""
    known = _positions(verified_events)
    coverage, raw_bytes = [], 0
    for block, block_hash in _blocks(blocks):
        transactions = []
        for index, entry in enumerate(block["transactions"]):
            if type(entry) is dict and set(entry) == {"txid_ref"}:
                raw = known.get((block_hash, index))
                if raw is None or _display_hash(raw) != entry["txid_ref"]:
                    raise ValueError("coverage reference not proved at the claimed block position")
            else:
                raw = decode_bytes(entry)
            raw_bytes += len(raw)
            if raw_bytes > MAX_CONTEXT_BYTES:
                raise ValueError("expanded coverage exceeds the raw transaction byte limit")
            transactions.append(raw.hex())
        coverage.append({"header_hex": block["header_hex"], "transactions": transactions})
    return coverage
