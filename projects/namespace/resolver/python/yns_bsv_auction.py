"""Replay one fixed-root auction from independently selected BSV block data."""

from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from struct import pack

from yns_bsv_coverage import MAX_VOUT, REQUEST_SCHEMA, _checkout_operation, _hash_bytes, _retained_operation, verify_coverage
from yns_bsv_transfer import LABEL
from yns_fourthgraph import _backend, _fields, _hex, _integer


PROFILE = "yns.bsv-auction-replay/1"
MARKER = b"YNSA\x01"
NULL_OUTPOINT = (bytes(32), MAX_VOUT)


def _commit(domain, *fields):
    return sha256(PROFILE.encode() + b"\x00" + domain + b"\x00" + b"".join(fields)).digest()


def _outpoint(row):
    _fields("root outpoint", row, ("txid", "vout"))
    key = _hash_bytes("root transaction ID", row["txid"]), _integer("root vout", row["vout"], MAX_VOUT)
    if key == NULL_OUTPOINT:
        raise ValueError("root outpoint cannot be coinbase's null input")
    return key


def _wire(key):
    return key[0] + pack("<I", key[1])


def _display(key):
    return {"txid": key[0][::-1].hex(), "vout": key[1]}


def _positive(name, value, limit):
    value = _integer(name, value, limit)
    if value == 0:
        raise ValueError(f"{name} must be positive")
    return value


@dataclass(frozen=True)
class _Auction:
    free: tuple
    credential: tuple
    tip: tuple
    bidder: bytes
    zone: bytes
    price: int
    deadline: int


class AuctionProfile:
    """Use canonical outputs for a research profile with ordinary P2PK locks.

    The keys authorize the actual BSV spends. The overlay enforces auction
    rules when it accepts successors. This profile cannot force settlement
    or stop a key holder from spending its UTXO outside the auction rules.
    """

    @_checkout_operation
    def __init__(self, policy, checkout):
        self._checkout = Path(checkout).resolve()
        self.tx, self.payments, self.script = _backend(
            checkout, ("transaction", "native_payments", "script"),
        )
        _fields("auction policy", policy, (
            "chain", "root", "root_owner", "recipient", "label", "generation",
            "min_price", "lease_satoshis", "settle_fee", "response_blocks", "term_blocks",
        ))
        # Hash of the selected network's genesis block, in display order.
        chain = _hash_bytes("chain genesis", policy["chain"])
        self.root = _outpoint(policy["root"])
        self.root_owner = _hex("root owner", policy["root_owner"])
        self.recipient = _hex("auction recipient", policy["recipient"])
        self.root_lock = self.payments.p2pk_lock(self.root_owner)
        self.recipient_lock = self.payments.p2pk_lock(self.recipient)
        self.label = policy["label"]
        if not isinstance(self.label, str) or LABEL.fullmatch(self.label) is None:
            raise ValueError("auction profile requires a canonical root label")
        self.generation = _positive("generation", policy["generation"], (1 << 64) - 1)
        self.min_price = _positive("minimum price", policy["min_price"], self.tx.MAX_MONEY)
        self.lease_value = _positive("lease value", policy["lease_satoshis"], self.tx.MAX_MONEY)
        settle_fee = _positive("settlement fee", policy["settle_fee"], self.tx.MAX_MONEY - self.lease_value)
        self.credential_value = self.lease_value + settle_fee
        self.window = _positive("response blocks", policy["response_blocks"], MAX_VOUT)
        self.term = _positive("lease term", policy["term_blocks"], MAX_VOUT)
        label = self.label.encode("ascii")
        self.namespace = _commit(b"namespace", chain, _wire(self.root), self.root_owner)
        self.terms = _commit(
            b"terms", self.namespace, bytes([len(label)]), label, self.recipient,
            pack("<QQQQII", self.generation, self.min_price, self.lease_value, settle_fee, self.window, self.term),
        )

    def round_id(self, free):
        return _commit(b"round", self.terms, _wire(free))

    def _marker(self, step, digest, zone=b""):
        return self.tx.Output(0, b"\x00\x6a" + self.script.push(MARKER + step + digest + zone))

    @_retained_operation
    def allocation_outputs(self):
        return (self.tx.Output(self.credential_value, self.root_lock), self._marker(b"F", self.terms))

    @_retained_operation
    def opening_outputs(self, free, bidder, zone, price):
        return (
            self.tx.Output(self.credential_value, self.root_lock),
            self.tx.Output(price, self.payments.p2pk_lock(bidder)),
            self._marker(b"O", self.round_id(free), zone),
        )

    @_retained_operation
    def bidding_outputs(self, free, bidder, zone, price, previous_bidder, previous_price):
        return (
            self.tx.Output(price, self.payments.p2pk_lock(bidder)),
            self.tx.Output(previous_price, self.payments.p2pk_lock(previous_bidder)),
            self._marker(b"B", self.round_id(free), zone),
        )

    @_retained_operation
    def settlement_outputs(self, free, bidder, price):
        return (
            self.tx.Output(self.lease_value, self.payments.p2pk_lock(bidder)),
            self.tx.Output(price, self.recipient_lock),
            self._marker(b"S", self.round_id(free)),
        )

    def _bid_fields(self, output, metadata):
        bidder = output.script[1:-1]
        if not self.script.is_compressed_public_key(bidder):
            raise ValueError("invalid bidder key")
        if not self.min_price <= output.value <= self.tx.MAX_MONEY:
            raise ValueError("bid price outside range")
        return bidder, metadata.script[-32:], output.value

    def _entry(self, key, auction, height):
        return {
            "outpoint": _display(key),
            "output": {
                "type": "lease", "label": self.label, "generation": self.generation,
                "owner": auction.bidder.hex(), "expiry": height + self.term, "zone": auction.zone.hex(),
                "satoshis": self.lease_value,
            },
        }


def _ordered_inputs(actual, required, optional_funding=False):
    return (len(set(actual)) == len(actual) and NULL_OUTPOINT not in actual
            and actual[:len(required)] == required
            and len(required) <= len(actual) <= len(required) + optional_funding)


@_checkout_operation
def replay_auction(policy, blocks, checkout, *, checkpoint, target, transaction_counts):
    """Replay complete data as a control in a caller-accepted validation environment."""
    profile = AuctionProfile(policy, checkout)
    _fields("root checkpoint", checkpoint, ("block_hash", "height"))
    anchor_height = _integer("root height", checkpoint["height"], MAX_VOUT)
    coverage = verify_coverage(
        {"schema": REQUEST_SCHEMA, "blocks": blocks, "tracked_outpoints": [_display(profile.root)]},
        checkout, target=target, transaction_counts=transaction_counts, anchor=checkpoint["block_hash"],
    )
    target_height = _integer("target height", anchor_height + len(blocks), MAX_VOUT)
    observations = (
        (covered["block_hash"], height, index, profile.tx.Transaction.parse(bytes.fromhex(raw)))
        for height, (block, covered) in enumerate(
            zip(blocks, coverage["blocks"], strict=True), anchor_height + 1,
        )
        for index, raw in enumerate(block["transactions"])
    )
    return _replay_observations(profile, observations, coverage["target"], target_height, "complete_range")


@_checkout_operation
def replay_announced_auction(policy, feed, checkout, *, target):
    """Apply verified Gossip events without establishing that all relevant events arrived."""
    profile = AuctionProfile(policy, checkout)
    return _replay_observations(
        profile, feed.confirmed_events(target), target.lower(), feed.target_height(target), "observed_only",
    )


def _replay_observations(profile, observations, target, target_height, currentness):
    state, watched, auction, entry = "uninitialized", (), None, None
    events = []
    for block_hash, height, index, tx in observations:
        if state == "uninitialized" and tx.txid_wire() == profile.root[0]:
            vout = profile.root[1]
            if vout >= len(tx.outputs) or tx.outputs[vout] != profile.tx.Output(
                profile.credential_value, profile.root_lock,
            ):
                raise ValueError("fixed root does not identify the configured control output")
            state, watched = "root", (profile.root,)
            events.append({
                "block": block_hash, "height": height, "index": index, "txid": tx.txid(),
                "from": "uninitialized", "to": state, "detail": state,
            })
            continue
        inputs = tuple((item.txid, item.vout) for item in tx.inputs)
        if not any(key in inputs for key in watched):
            continue
        previous = state
        try:
            state, watched, auction, entry = _advance(
                profile, state, watched, auction, tx, inputs, height,
            )
            detail = state
        except ValueError as error:
            # A SETTLE might spend a later valid bid that this peer has yet to receive.
            state = "spent_without_successor" if currentness == "complete_range" else "evidence_unavailable"
            watched, auction, entry = (), None, None
            detail = str(error)
        events.append({
            "block": block_hash, "height": height, "index": index, "txid": tx.txid(),
            "from": previous, "to": state, "detail": detail,
        })
    if state == "lease" and target_height >= entry["output"]["expiry"]:
        state = "expired"
    return {
        "profile": PROFILE, "namespace": profile.namespace.hex(), "label": profile.label,
        "block": target, "height": target_height, "status": state, "currentness": currentness,
        "entry": entry, "events": events,
    }


def _advance(profile, state, watched, auction, tx, inputs, height):
    def outpoint(index):
        return tx.txid_wire(), index

    if state == "root":
        if not _ordered_inputs(inputs, watched, optional_funding=True) or tx.outputs != profile.allocation_outputs():
            raise ValueError("wrong allocation input or ordered outputs")
        return "free", (outpoint(0),), None, None
    if state == "free":
        if not _ordered_inputs(inputs, watched, optional_funding=True) or len(tx.outputs) != 3:
            raise ValueError("wrong OPEN inputs or output count")
        bidder, zone, price = profile._bid_fields(tx.outputs[1], tx.outputs[2])
        if tx.outputs != profile.opening_outputs(watched[0], bidder, zone, price):
            raise ValueError("OPEN outputs do not bind the genuine Free")
        deadline = _integer("bid deadline", height + profile.window, MAX_VOUT)
        auction = _Auction(watched[0], outpoint(0), outpoint(1), bidder, zone, price, deadline)
        return "auction", (auction.credential, auction.tip), auction, None
    if state == "lease":
        raise ValueError("lease consumed outside this auction profile")

    if auction.credential in inputs:
        if not _ordered_inputs(inputs, (auction.credential, auction.tip)):
            raise ValueError("SETTLE must consume the genuine credential and current auction tip")
        if height <= auction.deadline or height + profile.term > MAX_VOUT:
            raise ValueError("SETTLE is outside the lease delivery window")
        if tx.outputs != profile.settlement_outputs(auction.free, auction.bidder, auction.price):
            raise ValueError("SETTLE changed the winner, payout or ordered outputs")
        return "lease", (outpoint(0),), None, profile._entry(outpoint(0), auction, height)

    if (not _ordered_inputs(inputs, (auction.tip,), optional_funding=True)
            or len(inputs) != 2 or len(tx.outputs) != 3):
        raise ValueError("wrong BID inputs or output count")
    if height > auction.deadline:
        raise ValueError("BID arrived after the closing height")
    bidder, zone, price = profile._bid_fields(tx.outputs[0], tx.outputs[2])
    if price * 10 < auction.price * 11:
        raise ValueError("BID does not meet the ten percent increment")
    if tx.outputs != profile.bidding_outputs(auction.free, bidder, zone, price, auction.bidder, auction.price):
        raise ValueError("BID changed the auction, escrow or exact previous refund")
    deadline = _integer("bid deadline", height + profile.window, MAX_VOUT)
    updated = replace(auction, tip=outpoint(0), bidder=bidder, zone=zone, price=price, deadline=deadline)
    return "auction", (updated.credential, updated.tip), updated, None
