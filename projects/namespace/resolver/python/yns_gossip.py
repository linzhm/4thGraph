"""Track observed YNS lease spends from raw transactions and inclusion paths.

The caller selects BSV headers and authenticates the transaction count in
each block independently. Gossip can fill omissions that another peer knows
about. It gives no evidence that all spends were announced or received.
"""

from copy import copy
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from yns_bsv_coverage import (HEADER_BYTES, MAX_VOUT, _checkout_operation, _hash_bytes,
                              _retained_operation, _trusted_transaction_counts)
from yns_bsv_transfer import _Lease, _successor
from yns_fourthgraph import _backend, _fields, _hex, _integer
from yns_namespace import approved_session


MAX_TRANSACTION_BYTES = 16 * 1024 * 1024
DEFAULT_TRANSACTION_BYTES = 4 * 1024 * 1024


class EventTooLarge(ValueError):
    """A well-framed event exceeds this receiver's configured resource limit."""


class _DiskObservations:
    """Temporary, disk-backed live index rebuilt from the durable peer journal."""

    def __init__(self):
        self.db = sqlite3.connect("", check_same_thread=False)
        self.db.execute("PRAGMA cache_size = -4096")
        self.db.execute("PRAGMA temp_store = FILE")
        self.db.execute("CREATE TABLE observations (seq INTEGER PRIMARY KEY, txid TEXT NOT NULL, "
                        "block_hash TEXT NOT NULL, position INTEGER NOT NULL, raw TEXT NOT NULL, "
                        "siblings TEXT NOT NULL, UNIQUE(txid, block_hash))")
        self.db.execute("CREATE INDEX observations_by_block ON observations (block_hash, position)")

    def __del__(self):
        connection = getattr(self, "db", None)
        if connection is not None:
            connection.close()

    @staticmethod
    def _observation(row):
        return _Observation(row[0], row[1], row[2], tuple(json.loads(row[3])))

    def __contains__(self, key):
        return self.db.execute("SELECT 1 FROM observations WHERE txid=? AND block_hash=?", key).fetchone() is not None

    def __getitem__(self, key):
        row = self.db.execute("SELECT raw, block_hash, position, siblings FROM observations "
                              "WHERE txid=? AND block_hash=?", key).fetchone()
        if row is None:
            raise KeyError(key)
        return self._observation(row)

    def __len__(self):
        return self.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]

    def add(self, key, item):
        self.db.execute("INSERT OR IGNORE INTO observations(txid, block_hash, position, raw, siblings) "
                        "VALUES (?, ?, ?, ?, ?)", (*key, item.position, item.transaction_hex,
                                                 json.dumps(item.siblings, separators=(",", ":"))))
        self.db.commit()

    def items(self):
        rows = self.db.execute("SELECT txid, block_hash, raw, block_hash, position, siblings "
                               "FROM observations ORDER BY seq")
        for row in rows:
            yield (row[0], row[1]), self._observation(row[2:])

    def keys(self):
        return self.db.execute("SELECT txid, block_hash FROM observations ORDER BY seq")

    def values(self):
        return (value for _, value in self.items())

    def page(self, first, end):
        rows = self.db.execute("SELECT txid, raw, block_hash, position, siblings FROM observations "
                               "ORDER BY seq LIMIT ? OFFSET ?", (end - first, first))
        for row in rows:
            yield row[0], self._observation(row[1:]).event()

    def block(self, block_hash):
        rows = self.db.execute("SELECT raw, block_hash, position, siblings FROM observations "
                               "WHERE block_hash=? ORDER BY position", (block_hash,))
        return [self._observation(row).event() for row in rows]

    def txid_blocks(self, txid):
        return (row[0] for row in self.db.execute("SELECT block_hash FROM observations WHERE txid=?", (txid,)))


def _display_hash(name, value):
    return _hash_bytes(name, value)[::-1].hex()


@dataclass(frozen=True)
class _Header:
    previous: str
    height: int
    merkle_root: bytes
    transaction_count: int
    ancestors: tuple[str, ...]


@dataclass(frozen=True)
class _Observation:
    transaction_hex: str
    block_hash: str
    position: int
    siblings: tuple[str, ...]

    def event(self):
        return {
            "transaction_hex": self.transaction_hex,
            "block_hash": self.block_hash,
            "position": self.position,
            "siblings": list(self.siblings),
        }


def _verify_path(txid, position, siblings, header, hash256):
    """Check a minimal path. Duplicate-last padding is derived from the trusted tree shape."""
    width = header.transaction_count
    position = _integer("transaction position", position, width - 1)
    if not isinstance(siblings, list) or len(siblings) > (width - 1).bit_length():
        raise ValueError("invalid inclusion siblings")
    remaining = (_hash_bytes("inclusion sibling", sibling) for sibling in siblings)
    root = txid
    while width > 1:
        if position == width - 1 and width % 2:
            root = hash256(root + root)
        else:
            sibling_hash = next(remaining, None)
            if sibling_hash is None:
                raise ValueError("incomplete transaction inclusion path")
            if sibling_hash == root:
                raise ValueError("invalid duplicate sibling outside duplicate-last padding")
            root = hash256(sibling_hash + root if position % 2 else root + sibling_hash)
        position //= 2
        width = (width + 1) // 2
    if next(remaining, None) is not None:
        raise ValueError("extra transaction inclusion sibling")
    if root != header.merkle_root:
        raise ValueError("transaction inclusion path does not match the accepted header")


def _confirmed_transaction_id(tx, raw, position, siblings, header):
    transaction = tx.Transaction.parse(raw)
    if not transaction.inputs or not transaction.outputs:
        raise ValueError("gossip transaction needs inputs and outputs")
    if any(item.txid == bytes(32) and item.vout == MAX_VOUT for item in transaction.inputs):
        raise ValueError("coinbase cannot be a gossip lease spend")
    txid = tx.hash256(raw)
    _verify_path(txid, position, siblings, header, tx.hash256)
    return txid[::-1].hex()


def verify_transaction_in_block(tx, raw, position, siblings, *, authenticated_header, transaction_count):
    """Check inclusion in an already authenticated block without a linked branch."""
    if type(raw) is not bytes or len(raw) > MAX_TRANSACTION_BYTES:
        raise ValueError("transaction exceeds the inclusion byte limit")
    if type(authenticated_header) is not bytes or len(authenticated_header) != HEADER_BYTES:
        raise ValueError("inclusion needs an authenticated BSV header")
    count = _integer("authenticated block transaction count", transaction_count, MAX_VOUT)
    if count == 0:
        raise ValueError("inclusion needs a positive block transaction count")
    shape = SimpleNamespace(merkle_root=authenticated_header[36:68], transaction_count=count)
    return _confirmed_transaction_id(tx, raw, position, siblings, shape)


class ConfirmedEvents:
    """Bounded observation inventory with a caller-selected branch and no block bodies.

    Inventory is an exact list, capped at max_events. It includes confirmed
    observations that have no known predecessor yet. A live deployment would
    need admission, eviction and paged or reconciled inventory policies.
    """

    @_checkout_operation
    def __init__(self, checkpoint, checkout, *, max_events=256, max_transaction_bytes=DEFAULT_TRANSACTION_BYTES):
        self._checkout = Path(checkout).resolve()
        self.tx, self.payments, self.script = _backend(checkout, ("transaction", "native_payments", "script"))
        self.max_transaction_bytes = _integer("transaction byte limit", max_transaction_bytes, MAX_TRANSACTION_BYTES)
        if not self.max_transaction_bytes:
            raise ValueError("transaction byte limit must be positive")
        self._disk_backed = False
        self._initialize_checkpoint(checkpoint, max_events)

    def _initialize_checkpoint(self, checkpoint, max_events):
        _fields("gossip checkpoint", checkpoint, ("block_hash", "height"))
        self._anchor = _display_hash("checkpoint block hash", checkpoint["block_hash"])
        self._height = _integer("checkpoint height", checkpoint["height"], MAX_VOUT)
        self._max_events = _integer("max_events", max_events, MAX_VOUT)
        if self._max_events == 0:
            raise ValueError("max_events must be positive")
        self._headers = {}
        self._clear_observations()

    def _clear_observations(self):
        self._events = _DiskObservations() if self._disk_backed else {}
        self._event_blocks = {}
        self._block_observations = {}
        self._ingest_order = []

    def use_disk_storage(self):
        """Move live observations to bounded-cache temporary SQLite storage."""
        if self._disk_backed:
            return
        previous = self._events
        self._disk_backed = True
        self._clear_observations()
        for key, item in previous.items():
            self._events.add(key, item)

    def without_observations(self):
        """Copy validated header metadata into an independent event inventory."""
        index = copy(self)
        index._headers = self._headers.copy()
        index._clear_observations()
        return index

    def fork(self):
        """Copy this inventory for a batch that publishes only after its session succeeds.

        A source-approval session checks source, not a transaction across calls.
        Copying the inventory takes space and time proportional to its size.
        """
        index = copy(self)
        index._headers = self._headers.copy()
        index._clear_observations()
        for key, item in self._events.items():
            index._record_observation(key, item)
        return index

    def at_checkpoint(self, checkpoint):
        """Create an empty event inventory for an independently selected checkpoint."""
        index = ConfirmedEvents.__new__(ConfirmedEvents)
        index._checkout = self._checkout
        index.tx, index.payments, index.script = self.tx, self.payments, self.script
        index.max_transaction_bytes = self.max_transaction_bytes
        index._disk_backed = self._disk_backed
        index._initialize_checkpoint(checkpoint, self._max_events)
        return index

    def _height_of(self, block_hash):
        if block_hash == self._anchor:
            return self._height
        header = self._header(block_hash)
        if header is None:
            raise ValueError("block is outside the caller-selected header branches")
        return header.height

    def _header(self, block_hash):
        return self._headers.get(block_hash)

    def target_height(self, target):
        return self._height_of(_display_hash("view target", target))

    def has_confirmation_block(self, block):
        """Check for a registered block with verifiable transaction inclusion."""
        return self._header(_display_hash("confirmation block hash", block)) is not None

    def block_at_height(self, target, height):
        """Return one ancestor of the caller-selected tip without walking the full range."""
        target = _display_hash("view target", target)
        height = _integer("requested block height", height, MAX_VOUT)
        distance = self._height_of(target) - height
        if height < self._height or distance < 0:
            raise ValueError("height is outside the selected branch range")
        while distance:
            power = distance.bit_length() - 1
            target = self._headers[target].ancestors[power]
            distance -= 1 << power
        return target

    def header_at_height(self, target, height):
        block = self.block_at_height(target, height)
        if block == self._anchor:
            raise ValueError("confirmation needs a registered post-checkpoint header")
        return block, self._header(block)

    def register_branch(self, headers, transaction_counts, *, target):
        """Add ordered raw header hex supplied by the caller, with authenticated counts.

        A range starts from the checkpoint or a previously registered header.
        This method checks linkage and the expected endpoint. Validation and
        selection of the actual BSV chain belong to the caller.
        """
        with approved_session(self._checkout):
            result, pending = self._register_branch(headers, transaction_counts, target=target)
        self._headers.update(pending)
        return result

    def _register_branch(self, headers, transaction_counts, *, target):
        target = _display_hash("branch target", target)
        counts = _trusted_transaction_counts(transaction_counts)
        if not isinstance(headers, list):
            raise ValueError("branch headers must be an array")
        if not headers:
            self._height_of(target)
            return target, {}
        pending = {}
        previous = None
        for raw in headers:
            if not isinstance(raw, str) or len(raw) != 2 * HEADER_BYTES:
                raise ValueError("expected an 80-byte BSV block header")
            header = _hex("branch header", raw)
            parent = header[4:36][::-1].hex()
            if previous is None:
                height = self._height_of(parent)
            elif parent != previous:
                raise ValueError("branch headers do not connect in order")
            height = _integer("branch height", height + 1, MAX_VOUT)
            digest = self.tx.hash256(header)
            display = digest[::-1].hex()
            if digest not in counts:
                raise ValueError("missing independently authenticated transaction count")
            # A jump at offset i follows exactly 2**i ancestors. Compose
            # jumps from already accepted or pending linked headers only.
            jumps = [parent]
            for power in range(1, (height - self._height).bit_length()):
                middle = jumps[-1]
                previous_header = pending.get(middle) or self._headers[middle]
                jumps.append(previous_header.ancestors[power - 1])
            accepted = _Header(parent, height, header[36:68], counts[digest], tuple(jumps))
            if display in self._headers and self._headers[display] != accepted:
                raise ValueError("accepted block header context changed")
            pending[display] = accepted
            previous = display
        if previous != target:
            raise ValueError("header range does not match the caller-selected target")
        return target, pending

    def _inspect_event(self, event):
        _fields("gossip event", event, ("transaction_hex", "block_hash", "position", "siblings"))
        block_hash = _display_hash("event block hash", event["block_hash"])
        header = self._header(block_hash)
        if header is None:
            raise ValueError("event needs a registered post-checkpoint block")
        raw = event["transaction_hex"]
        if not isinstance(raw, str):
            raise ValueError("transaction exceeds the gossip fixture byte limit or is not hex")
        if len(raw) > 2 * self.max_transaction_bytes:
            raise EventTooLarge("transaction exceeds the receiver's configured byte limit")
        raw = _hex("gossip transaction", raw)
        txid = _confirmed_transaction_id(self.tx, raw, event["position"], event["siblings"], header)
        key = (txid, block_hash)
        observation = _Observation(raw.hex(), block_hash, event["position"],
                                   tuple(sibling.lower() for sibling in event["siblings"]))
        if key in self._events:
            if self._events[key] != observation:
                raise ValueError("conflicting inclusion metadata for a known event")
        elif not self._disk_backed and len(self._events) == self._max_events:
            raise ValueError("gossip fixture inventory limit reached")
        return key, observation

    @_retained_operation
    def validate_event(self, event):
        """Check admissibility without modifying inventory."""
        key, _ = self._inspect_event(event)
        return {"txid": key[0], "block_hash": key[1]}

    def ingest(self, event):
        """Check one raw transaction and inclusion proof before adding it to inventory."""
        with approved_session(self._checkout):
            key, observation = self._inspect_event(event)
        self._record_observation(key, observation)
        return {"txid": key[0], "block_hash": key[1]}

    def _record_observation(self, key, observation):
        if self._disk_backed:
            self._events.add(key, observation)
            return
        if key not in self._events:
            self._ingest_order.append(key)
            self._block_observations.setdefault(observation.block_hash, {})[observation.position] = key
        self._events[key] = observation
        self._event_blocks.setdefault(key[0], set()).add(key[1])

    def _retain_observations(self, previous, admissions):
        """Reuse durable observations whose exact header prefix was independently matched."""
        if not self._disk_backed and len(admissions) + len(self._events) > self._max_events:
            raise ValueError("gossip fixture inventory limit reached")
        for key in admissions:
            self._record_observation(key, previous._events[key])

    def _order_admissions(self, admissions):
        self._ingest_order.sort(key=lambda key: admissions[key][0])

    def inventory(self):
        return [{"txid": txid, "block_hash": block_hash} for txid, block_hash in sorted(self._events.keys())]

    def observation_count(self):
        return len(self._events) if self._disk_backed else len(self._ingest_order)

    def observation_page(self, first, end):
        """Iterate the requested portion of the append-only observation order."""
        if self._disk_backed:
            yield from self._events.page(first, end)
            return
        for position in range(first, end):
            key = self._ingest_order[position]
            yield key[0], self._events[key].event()

    def has_observation(self, txid, block_hash):
        return (txid, block_hash) in self._events

    def observed_block(self, block_hash):
        """Return locally known observations of one exact block in position order."""
        block = _display_hash("observed block hash", block_hash)
        if self._disk_backed:
            return self._events.block(block)
        positions = self._block_observations.get(block, {})
        return [self._events[positions[position]].event() for position in sorted(positions)]

    def delta(self, remote_inventory):
        """Return independently verifiable events absent from the peer inventory."""
        if not isinstance(remote_inventory, list) or len(remote_inventory) > (MAX_VOUT if self._disk_backed else self._max_events):
            raise ValueError("invalid or oversized remote gossip inventory")
        remote = set()
        for item in remote_inventory:
            _fields("inventory item", item, ("txid", "block_hash"))
            remote.add((_display_hash("inventory txid", item["txid"]),
                        _display_hash("inventory block hash", item["block_hash"])))
        return [self._events[key].event() for key in sorted(set(self._events.keys()) - remote)]

    def _selected_observations(self, target, txids):
        target = _display_hash("view target", target)
        target_height = self._height_of(target)
        if txids is None:
            branch = set()
            block_hash = target
            while block_hash != self._anchor:
                branch.add(block_hash)
                block_hash = self._header(block_hash).previous
            observations = (item for item in self._events.values() if item.block_hash in branch)
        else:
            def on_branch(block_hash):
                height = self._height_of(block_hash)
                return height <= target_height and self.block_at_height(target, height) == block_hash

            observations = (
                self._events[(txid, block_hash)]
                for txid in txids for block_hash in (self._events.txid_blocks(txid) if self._disk_backed
                                                      else self._event_blocks.get(txid, ()))
                if on_branch(block_hash)
            )
        return sorted(observations, key=lambda item: (self._height_of(item.block_hash), item.position))

    def source_events(self, target, *, txids=None):
        """Return raw point proofs from the selected branch, optionally by txid."""
        requested = None if txids is None else {_display_hash("requested event txid", value) for value in txids}
        return [event.event() for event in self._selected_observations(target, requested)]

    @_retained_operation
    def confirmed_events(self, target):
        """Return (display block hash, height, position, parsed transaction) in branch order."""
        return [
            (event.block_hash, self._height_of(event.block_hash), event.position,
             self.tx.Transaction.parse(bytes.fromhex(event.transaction_hex)))
            for event in self._selected_observations(target, None)
        ]


class GossipIndex(ConfirmedEvents):
    """Replay observed transfers from a caller-authenticated lease checkpoint."""

    @_checkout_operation
    def __init__(self, lease, checkpoint, checkout, *, max_events=256):
        super().__init__(checkpoint, checkout, max_events=max_events)
        self._lease = _Lease.parse(lease, self.script.is_compressed_public_key, self.tx.MAX_MONEY)
        if self._height >= self._lease.expiry_height:
            raise ValueError("the established lease must be live at the checkpoint")

    @_retained_operation
    def view(self, target):
        """Apply the observed path up to the selected target, with no freshness claim."""
        target = _display_hash("view target", target)
        target_height = self._height_of(target)
        active = self._lease
        spent = set()
        applied = []
        unlinked = []
        for block_hash, height, position, transaction in self.confirmed_events(target):
            inputs = [(item.txid, item.vout) for item in transaction.inputs]
            if spent.intersection(inputs):
                raise ValueError("selected observations repeat a tracked lease spend")
            reference = {"txid": transaction.txid(), "block_hash": block_hash, "position": position}
            current = (active.txid, active.vout) if active is not None else None
            matches = [index for index, outpoint in enumerate(inputs) if outpoint == current]
            if not matches:
                unlinked.append(reference)
                continue
            spent.add(current)
            active, reason = _successor(
                active, transaction, matches, height, self.tx, self.payments, self.script,
            )
            applied.append({
                **reference,
                "status": "transferred" if active is not None else "spent_without_successor",
                "reason": reason,
            })
        return {
            "target": target,
            "target_height": target_height,
            "status": "historical" if active is not None else "spent_without_successor",
            "latest_proven": False,
            "lease": active.record() if active is not None else None,
            "applied": applied,
            "unlinked": unlinked,
        }
