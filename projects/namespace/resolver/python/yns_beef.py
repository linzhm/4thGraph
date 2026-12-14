"""BRC-62 V1 transport for confirmed YNS source transactions.

This profile uses one canonical single-transaction BUMP per transaction.
The caller supplies the selected, linked headers and authenticated counts
through ConfirmedEvents. A valid package proves inclusion of its supplied
transactions. YNS ancestry, Script execution and currentness are separate.
"""

from dataclasses import dataclass
from functools import wraps
from inspect import signature

from yns_bsv_coverage import MAX_COMPACT_SIZE, MAX_VOUT, _hash_bytes
from yns_gossip import MAX_TRANSACTION_BYTES, _display_hash, _verify_path
from yns_namespace import approved_session


BEEF_V1 = b"\x01\x00\xbe\xef"
MAX_BEEF_BYTES = 32 * 1024 * 1024


def _feed_operation(function):
    """Verify a public operation against its feed's retained checkout."""
    parameters = signature(function)
    @wraps(function)
    def call(*args, **kwargs):
        feed = parameters.bind(*args, **kwargs).arguments["feed"]
        with approved_session(feed._checkout):
            return function(*args, **kwargs)
    return call


@dataclass(frozen=True)
class _Bump:
    height: int
    # A level contains (offset, flags, hash in wire order) tuples.
    levels: tuple


def _transaction_set(txids):
    if txids is None:
        return None
    values = [_display_hash("expected transaction ID", txid) for txid in txids]
    if len(set(values)) != len(values) or not values:
        raise ValueError("expected transaction IDs must be nonempty and unique")
    return set(values)


def _single_bump(height, position, transaction_count, txid, siblings):
    remaining = iter(siblings)
    levels = [[(position, 2, txid)]]
    while transaction_count > 1:
        level = levels[-1]
        sibling_offset = position ^ 1
        if sibling_offset == transaction_count:
            level.append((sibling_offset, 1, b""))
        else:
            sibling = next(remaining, None)
            if sibling is None:
                raise ValueError("incomplete BUMP path")
            level.append((sibling_offset, 0, sibling))
        position //= 2
        transaction_count = (transaction_count + 1) // 2
        if transaction_count > 1:
            levels.append([])
    if next(remaining, None) is not None:
        raise ValueError("extra BUMP path sibling")
    return _Bump(height, tuple(tuple(sorted(level)) for level in levels))


def _encode_bump(bump, compact):
    parts = [compact(bump.height), bytes([len(bump.levels)])]
    for level in bump.levels:
        parts.append(compact(len(level)))
        for offset, flags, digest in level:
            parts.extend((compact(offset), bytes([flags]), digest))
    return b"".join(parts)


@_feed_operation
def export_beef_v1(feed, *, target, txids=None):
    """Export verified gossip events; txids optionally restricts the exact set."""
    requested = _transaction_set(txids)
    events = feed.source_events(target, txids=requested)
    compact = feed.tx.compact
    paths, transactions, actual = [], [], set()
    for index, row in enumerate(events):
        height = feed.target_height(row["block_hash"])
        _, header = feed.header_at_height(target, height)
        raw = bytes.fromhex(row["transaction_hex"])
        position = row["position"]
        siblings = [_hash_bytes("inclusion sibling", value) for value in row["siblings"]]
        txid = feed.tx.hash256(raw)
        actual.add(txid[::-1].hex())
        _verify_path(txid, position, row["siblings"], header, feed.tx.hash256)
        paths.append(_encode_bump(_single_bump(height, position, header.transaction_count, txid, siblings), compact))
        transactions.append(raw + b"\x01" + compact(index))
    if not events or len(actual) != len(events) or (requested is not None and actual != requested):
        raise ValueError("BEEF source transaction set is empty, duplicated or incomplete")
    payload = b"".join((BEEF_V1, compact(len(paths)), *paths, compact(len(transactions)), *transactions))
    if len(payload) > MAX_BEEF_BYTES:
        raise ValueError("BEEF exceeds the configured source package byte limit")
    return payload


class _Reader:
    def __init__(self, payload, compact):
        self.payload = payload
        self.offset = 0
        self.encode_compact = compact

    def take(self, size):
        end = self.offset + size
        if end > len(self.payload):
            raise ValueError("truncated BEEF")
        result = self.payload[self.offset:end]
        self.offset = end
        return result

    def compact(self, maximum=MAX_COMPACT_SIZE):
        prefix = self.take(1)
        lead = prefix[0]
        body = self.take({253: 2, 254: 4, 255: 8}.get(lead, 0))
        value = int.from_bytes(body, "little") if body else lead
        if value > maximum or prefix + body != self.encode_compact(value):
            raise ValueError("noncanonical or oversized BEEF CompactSize")
        return value

    def bump(self):
        height = self.compact(MAX_VOUT)
        depth = self.take(1)[0]
        if not 1 <= depth <= 64:
            raise ValueError("invalid BUMP depth")
        levels = []
        for level in range(depth):
            count = self.compact(2 if level == 0 else 1)
            if count == 0:
                raise ValueError("empty single-transaction BUMP level")
            nodes = []
            for _ in range(count):
                offset = self.compact()
                flags = self.take(1)[0]
                if flags not in (0, 1, 2):
                    raise ValueError("invalid BUMP flags")
                nodes.append((offset, flags, b"" if flags == 1 else self.take(32)))
            levels.append(tuple(nodes))
        return _Bump(height, tuple(levels))

    def transaction(self, tx_api):
        # RawTx has no BEEF length prefix. Find its boundary from wire fields,
        # delegating the defensive canonical transaction parse to 4thGraph.
        start = self.offset
        self.take(4)
        for _ in range(self.compact(MAX_TRANSACTION_BYTES // 41)):
            self.take(36)
            self.take(self.compact(MAX_TRANSACTION_BYTES))
            self.take(4)
        for _ in range(self.compact(MAX_TRANSACTION_BYTES // 9)):
            self.take(8)
            self.take(self.compact(MAX_TRANSACTION_BYTES))
        self.take(4)
        if self.offset - start > MAX_TRANSACTION_BYTES:
            raise ValueError("transaction exceeds the BEEF source byte limit")
        raw = self.payload[start:self.offset]
        transaction = tx_api.Transaction.parse(raw)
        if not transaction.inputs or not transaction.outputs:
            raise ValueError("BEEF transaction must contain inputs and outputs")
        if any(item.txid == bytes(32) and item.vout == MAX_VOUT for item in transaction.inputs):
            raise ValueError("coinbase is outside the confirmed gossip source profile")
        return raw, transaction


def _event_from_bump(raw, transaction, bump, block_hash, header, hash256):
    txid = transaction.txid_wire()
    anchors = [(offset, digest) for offset, flags, digest in bump.levels[0] if flags == 2]
    if len(anchors) != 1 or anchors[0][1] != txid:
        raise ValueError("BUMP anchor does not match the actual raw transaction")
    position = anchors[0][0]
    siblings = [digest for level in bump.levels for _, flags, digest in level if flags == 0]
    display = [sibling[::-1].hex() for sibling in siblings]
    _verify_path(txid, position, display, header, hash256)
    if bump != _single_bump(bump.height, position, header.transaction_count, txid, siblings):
        raise ValueError("BUMP positions, flags or duplicate padding do not match the selected shape")
    event = {"transaction_hex": raw.hex(), "block_hash": block_hash, "position": position, "siblings": display}
    return (bump.height, position), event


@_feed_operation
def verify_beef_v1(payload, feed, *, target, expected_txids=None):
    """Check the confirmed-source profile and return verified events without ingestion.

    The independently configured feed supplies the selected branch and shape.
    An optional caller-selected txid set detects missing or substituted events.
    The exported BEEF does not claim this set exhausts all YNS history.
    """
    if not isinstance(payload, bytes) or len(payload) > MAX_BEEF_BYTES:
        raise ValueError("expected a bounded binary BEEF source package")
    target = _display_hash("BEEF target", target)
    feed.target_height(target)
    requested = _transaction_set(expected_txids)
    reader = _Reader(payload, feed.tx.compact)
    if reader.take(4) != BEEF_V1:
        raise ValueError("expected the BRC-62 V1 marker")
    paths = [reader.bump() for _ in range(reader.compact(feed._max_events))]
    count = reader.compact(feed._max_events)
    if count == 0 or count != len(paths):
        raise ValueError("expected one BUMP per confirmed source transaction")
    events, actual, selected = [], set(), {}
    previous = None
    for index, bump in enumerate(paths):
        raw, transaction = reader.transaction(feed.tx)
        if reader.take(1) != b"\x01" or reader.compact(count - 1) != index:
            raise ValueError("expected the transaction's canonical BUMP reference")
        txid = transaction.txid()
        if txid in actual:
            raise ValueError("duplicate BEEF source transaction")
        actual.add(txid)
        if bump.height not in selected:
            selected[bump.height] = feed.header_at_height(target, bump.height)
        block_hash, header = selected[bump.height]
        position, event = _event_from_bump(raw, transaction, bump, block_hash, header, feed.tx.hash256)
        if previous is not None and previous >= position:
            raise ValueError("BEEF source transactions are not in selected block order")
        previous = position
        events.append(event)
    if reader.offset != len(payload):
        raise ValueError("trailing bytes after BEEF source package")
    if requested is not None and actual != requested:
        raise ValueError("BEEF source transactions do not match the independently expected set")
    return events


def encode_unconfirmed_pair(parent, child, tx_api):
    """BRC-62 V1 raw transport only. No paths, no inclusion claim."""
    raw = (parent.serialize(), child.serialize())
    payload = BEEF_V1 + b"\x00\x02" + b"".join(item + b"\x00" for item in raw)
    decode_unconfirmed_pair(payload, tx_api)
    return payload


def decode_unconfirmed_pair(payload, tx_api):
    """Parse exactly two topologically ordered transactions without BUMPs."""
    if not isinstance(payload, bytes) or len(payload) > MAX_BEEF_BYTES:
        raise ValueError("expected bounded binary BEEF")
    reader = _Reader(payload, tx_api.compact)
    if reader.take(6) != BEEF_V1 + b"\x00\x02":
        raise ValueError("expected two transactions and zero BUMPs")
    pair = []
    for _ in range(2):
        raw, transaction = reader.transaction(tx_api)
        if reader.take(1) != b"\x00" or transaction.serialize() != raw:
            raise ValueError("expected canonical transaction without BUMP")
        pair.append(transaction)
    if reader.offset != len(payload):
        raise ValueError("trailing bytes after BEEF pair")
    if not any(i.txid == pair[0].txid_wire() for i in pair[1].inputs):
        raise ValueError("missing parent dependency")
    return tuple(pair)
