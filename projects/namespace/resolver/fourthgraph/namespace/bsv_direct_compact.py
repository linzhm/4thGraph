"""Compact V8 delivery evidence for the fixed-gate www.mo A profile."""

from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from bsv_zone_io import json_bytes, record_opening_value
from yns_bsv_coverage import MAX_VOUT
from yns_direct_bundle import decode_bytes, expand_coverage
from yns_direct_fixed_source import _lease_transition, compile_direct_fixed_profile
from yns_fourthgraph import _fields, _integer
from yns_lease_lineage import _Confirmed, _candidate, _confirmed_transactions, _display, _outpoint
from yns_outpoint_observation import _lease_coverage, verify_lease_coverage


COMPACT_SERVICE = "ls_yns_compact_lease_v1"
COMPACT_SCHEMA = "yns.direct-compact-lease/1"
COMPACT_SUCCESSOR_SCHEMA = "yns.direct-compact-lease/2"
COMPACT_QUERY = ("www.mo", "A")
MAX_COMPACT_PACKET = 3 * 1024 * 1024
JOURNAL_TAG = b"YNSDIR08"
JOURNAL_BYTES = 584
COMPACT_BYTES = 256
LABEL = b"mo"
VERSION = 8


@dataclass(frozen=True)
class CompactProvenance:
    """The host's independently approved native executable and V8 guest."""

    host: Path
    host_sha256: str
    image_id: str

    def __post_init__(self):
        host = Path(self.host)
        if not host.is_absolute():
            raise ValueError("the compact verifier path must be absolute")
        object.__setattr__(self, "host", host)
        for digest in (self.host_sha256, self.image_id):
            if type(digest) is not str or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("compact verifier pins must be 32-byte lowercase hexadecimal digests")

    @classmethod
    def from_environment(cls):
        values = tuple(os.environ.get(f"YNS_COMPACT_{name}") for name in ("HOST", "HOST_SHA256", "IMAGE_ID"))
        if not all(values):
            raise ValueError("approve the local compact verifier host, digest and guest image")
        return cls(*values)


@dataclass(frozen=True)
class _CompactLease:
    _feed: object
    _target: str
    _heads: tuple

    def lease_candidate(self, feed, *, target):
        if feed is not self._feed or target != self._target:
            raise ValueError("receipt Lease candidate is bound to the approved view")
        return self._heads[-1]

    def zone_before(self, position):
        for lease, _, confirmed in reversed(self._heads):
            if confirmed < position:
                if position[0] >= lease["expiry_height"]:
                    raise ValueError("parent Lease was expired at child OPEN")
                return lease["zone_root"]
        raise ValueError("parent Lease had not been delivered before child OPEN")


def public_context(chain, root, profile, term, tx):
    return delivery_context(chain, root, profile, term, tx, LABEL)


def delivery_context(chain, root, profile, term, tx, label):
    """Encode the V8 context. The compact resolver above always selects its own label."""
    policy = profile._auction
    root_wire = bytes.fromhex(root["txid"])[::-1] + pack("<I", root["vout"])
    return (bytes.fromhex(chain) + policy.domain + sha256(policy.auction_code).digest()
            + root_wire + pack("<Q", policy.price_floor)
            + sha256(profile.path.code).digest() + sha256(label).digest()
            + pack("<III", term, 0, VERSION) + sha256(policy.lease_code).digest()
            + tx.hash256(profile.path.free_output.serialize()))


def authenticate_receipt(pins, image, journal, receipt, receipt_format):
    from bsv_zone_io import read_bounded

    host = read_bounded(pins.host, 64 * 1024 * 1024)
    if sha256(host).hexdigest() != pins.host_sha256:
        raise ValueError("local receipt verifier differs from the independently approved executable")
    command = "verify-compact" if receipt_format == "compact" else "verify"
    started = perf_counter()
    # Run the checked executable and give it private copies of the exact
    # material this process decoded. Reopening peer paths could change bytes.
    with TemporaryDirectory(prefix="yns-v8-verify-") as directory:
        stage = Path(directory)
        binary = stage / "verify-receipt"
        binary.write_bytes(host)
        binary.chmod(0o700)
        (stage / "image").write_bytes(image)
        (stage / "journal").write_bytes(journal)
        (stage / "receipt").write_bytes(receipt)
        answer = subprocess.run(
            [str(binary), command, "image", "journal", "receipt"], cwd=stage, env={},
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60,
        )
        if answer.returncode:
            detail = answer.stderr[:256].decode(errors="replace").strip()
            raise ValueError(f"receipt verification failed: {detail}")
    return round((perf_counter() - started) * 1000, 3)


def anchor_position(row, txid, feed, target):
    from yns_gossip import _verify_path

    if (set(row) != {"txid", "height", "block_hash", "position", "transaction_count", "siblings"}
            or row["txid"] != txid[::-1].hex()):
        raise ValueError("anchor does not identify the exact journal transaction")
    height = _integer("anchor height", row["height"], MAX_VOUT)
    block, header = feed.header_at_height(target, height)
    if (row["block_hash"] != block or type(row["transaction_count"]) is not int
            or row["transaction_count"] != header.transaction_count):
        raise ValueError("anchor block or count differs from the independently approved branch")
    _verify_path(txid, row["position"], row["siblings"], header, feed.tx.hash256)
    return block, (height, row["position"])


def verified_delivery(chain, feed, profile, journal, anchors, term, *, expected_settlement=None):
    from namespace_project.direct_fixed_bid import script
    from namespace_project.direct_fixed_source import RESERVE

    public = journal[40:180] + journal[404:468] + journal[504:580]
    if public != public_context(chain["chain"], chain["root_outpoint"], profile, term, feed.tx):
        raise ValueError("journal policy, namespace, label or Lease terms differ from local approval")
    opening, pair, settlement = journal[180:212], journal[212:244], journal[244:276]
    if any(txid == bytes(32) for txid in (opening, pair, settlement)) or journal[368:404] != bytes(36):
        raise ValueError("expected a delivered fixed-height V8 journal without an observation")
    round_id, owner, zone = journal[276:308], journal[308:328], journal[328:360]
    quote = int.from_bytes(journal[360:368], "little")
    free, gate_bytes = journal[468:504], journal[580:584]
    gate = int.from_bytes(gate_bytes, "little")
    policy = profile._auction
    if (free[:32] == bytes(32) or free[32:] != bytes(4) or not 1 < gate < 500_000_000
            or not policy.price_floor <= quote <= feed.tx.MAX_MONEY - RESERVE
            or round_id != sha256(policy.domain + free + gate_bytes).digest()):
        raise ValueError("journal has an invalid sourced Free, gate, quote or round")

    expected = {"open", "settle"}
    if opening != pair:
        pair_names = set(anchors) - expected
        if len(pair_names) != 1:
            raise ValueError("expected one anchor for the distinct final BID")
        pair_name, = pair_names
        if pair_name not in {"bid", *(f"bid_{number}" for number in range(2, 32))}:
            raise ValueError("invalid final BID anchor name")
        expected.add(pair_name)
    else:
        pair_name = "open"
    if set(anchors) != expected:
        raise ValueError("anchor set differs from the journal auction endpoints")

    target = chain["view"]["target"]
    _, opened_at = anchor_position(anchors["open"], opening, feed, target)
    _, paired_at = anchor_position(anchors[pair_name], pair, feed, target)
    block, settled_at = anchor_position(anchors["settle"], settlement, feed, target)
    confirmed, _ = settled_at
    if ((opening != pair and opened_at >= paired_at) or paired_at >= settled_at
            or (expected_settlement is not None and expected_settlement != {"target": block, "height": confirmed})
            or confirmed < gate or confirmed > MAX_VOUT - term):
        raise ValueError("auction order, independently approved settlement or delivery height differs")

    # The approved V8 guest proves that this exact SETTLE txid delivers the
    # sole Lease output. Reconstruct the approved output template locally.
    state = b"\x03" + round_id + owner + zone + term.to_bytes(4, "little") + bytes(8) + public[248:]
    output = feed.tx.Output(RESERVE, script.push(state) + b"\xab" + policy.lease_code)
    lease = {"lease_outpoint": {"txid": settlement[::-1].hex(), "vout": 0}, "round_id": round_id.hex(),
             "owner_hash": owner.hex(), "zone_root": zone.hex(), "expiry_height": confirmed + term}

    return _CompactLease(feed, target, ((lease, output, settled_at),))


def _trace_successors(candidate, feed, profile, target, blocks, claimed, indexed, tracked=()):
    lease, _, creation = candidate.lease_candidate(feed, target=target)
    head = _outpoint("delivered Lease", lease["lease_outpoint"])
    expected = _outpoint("terminal Lease", claimed)
    heads = list(candidate._heads)
    sponsors, spent, covered = set(), set(), set()

    def visit(block, transactions):
        nonlocal head
        height = feed.target_height(block)
        for position, (txid, transaction) in enumerate(transactions):
            event = _Confirmed(transaction, block, (height, position))
            if txid in covered or indexed.get(txid, event) != event:
                raise ValueError("conflicting transactions in BEEF and Lease coverage")
            if (event.position > creation
                    and any((item.txid, item.vout) == head for item in transaction.inputs)):
                _, output, _ = heads[-1]
                action, expected_tx, state = _lease_transition(profile._auction, indexed, head[0], output, event)
                _candidate(action.upper(), transaction, expected_tx, spent)
                sponsors.add(transaction.inputs[1].txid)
                head = (txid, 0)
                lease = {"lease_outpoint": _display(*head), "round_id": state.round_id.hex(),
                         "owner_hash": state.owner.hex(), "zone_root": state.zone.hex(),
                         "expiry_height": _integer("direct Lease expiry", creation[0] + state.credits, MAX_VOUT)}
                heads.append((lease, transaction.outputs[0], event.position))
            indexed[txid] = event
            covered.add(txid)

    coverage = _lease_coverage(feed, target, creation, blocks, list(tracked),
                               allow_last_in_block=True, on_block=visit)
    if head != expected:
        raise ValueError("terminal Lease does not match actual covered transitions")
    return _CompactLease(feed, target, tuple(heads)), coverage["spends"], sponsors - covered


def _authenticate_delivery(chain, feed, profile, pins, journal, receipt, anchors, receipt_format,
                           expected_settlement=None):
    from namespace_project.direct_fixed_source import TERM_FIXTURE

    image = bytes.fromhex(pins.image_id)
    if len(journal) != JOURNAL_BYTES or journal[:8] != JOURNAL_TAG or journal[8:40] != image:
        raise ValueError("journal tag or length differs from the approved V8 image")
    if receipt_format == "compact" and len(receipt) != COMPACT_BYTES:
        raise ValueError("expected the exact 256-byte compact Groth16 seal")
    if type(anchors) is not dict:
        raise ValueError("invalid compact anchors")
    proof_ms = authenticate_receipt(pins, image, journal, receipt, receipt_format)
    candidate = verified_delivery(chain, feed, profile, journal, anchors, TERM_FIXTURE,
                                  expected_settlement=expected_settlement)
    return candidate, proof_ms


def verify_compact_parent(chain, feed, profile, pins, evidence, blocks, indexed, child_outpoint):
    """Authenticate the parent timeline and observe the child in the same coverage."""
    _fields("compact parent", evidence, ("journal", "receipt", "anchors", "lease_outpoint"))
    journal = decode_bytes(evidence["journal"], max_bytes=4 * ((JOURNAL_BYTES + 2) // 3))
    receipt = decode_bytes(evidence["receipt"], max_bytes=4 * ((COMPACT_BYTES + 2) // 3))
    candidate, _ = _authenticate_delivery(chain, feed, profile, pins, journal, receipt, evidence["anchors"], "compact")
    parent, spends, _ = _trace_successors(candidate, feed, profile, chain["view"]["target"], blocks,
                                          evidence["lease_outpoint"], indexed, [child_outpoint])
    return parent, not spends


def verify_selected_delivery(config, chain, feed, pins, journal, receipt, anchors, opening, blocks, *,
                             receipt_format="compact", expected_settlement=None, successor=None):
    """Check delivery, spend coverage and the Zone opening under one approved view."""
    from bsv_direct_lookup import _local_profile, _open_lease_record

    if type(opening) is not dict or set(opening) != {"proof", "policy", "cut"}:
        raise ValueError("expected only the ordinary record, policy and child-cut openings")
    if type(blocks) is not list:
        raise ValueError("invalid compact spend coverage")

    view = chain["view"]
    target, height = view["target"], view["height"]
    profile = compile_direct_fixed_profile(feed, **_local_profile(chain["chain"], chain["fourthgraph"]))
    candidate, proof_ms = _authenticate_delivery(
        chain, feed, profile, pins, journal, receipt, anchors, receipt_format, expected_settlement)
    lease, _, (confirmed, position) = candidate.lease_candidate(feed, target=target)
    if successor is None:
        status = verify_lease_coverage(candidate, feed, target=target, blocks=blocks,
                                       allow_last_in_block=True)["status"]
    else:
        claimed, funding = successor
        external = {} if funding is None else _confirmed_transactions(decode_bytes(funding), feed, target)
        timeline, _, used = _trace_successors(candidate, feed, profile, target, expand_coverage(blocks, []),
                                               claimed, external.copy())
        if used != external.keys():
            raise ValueError("confirmed funding does not match the actual covered transitions")
        lease, _, _ = timeline.lease_candidate(feed, target=target)
        status = "expired" if height >= lease["expiry_height"] else "current"
    result = {"status": status, "target": target, "height": height, "lease": lease,
              "settled_at": {"height": confirmed, "position": position},
              "creation_block_omitted": len(blocks) == height - confirmed, "receipt_verification_ms": proof_ms}
    if result["status"] == "current":
        record = _open_lease_record(config, lease["zone_root"], "www", "A", opening["proof"],
                                    (opening["policy"], opening["cut"]))
        result["status"] = record["status"]
        if record["status"] == "current":
            value = record_opening_value(record["record"])
            result["status"] = "record_absent" if value is None else "record"
            if value is not None:
                result["value"] = value
    return result


def verify_compact_packet(config, chain, feed, name, kind, packet, pins):
    """Adapt the bounded wire object to the direct resolver's verified result."""
    view = chain["view"]
    if (name, kind) != COMPACT_QUERY or type(packet) is not dict:
        raise ValueError("expected a compact Lease packet for this approved query and view")
    fields = {"schema", "target", "height", "receipt", "journal", "anchors", "opening", "coverage"}
    schema = packet.get("schema")
    if schema == COMPACT_SUCCESSOR_SCHEMA:
        fields.update(("lease_outpoint", "funding"))
    if (schema not in (COMPACT_SCHEMA, COMPACT_SUCCESSOR_SCHEMA) or set(packet) != fields
            or packet["target"] != view["target"]
            or type(packet["height"]) is not int or packet["height"] != view["height"]
            or len(json_bytes(packet)) > MAX_COMPACT_PACKET):
        raise ValueError("expected a compact Lease packet for this approved query and view")

    journal = decode_bytes(packet["journal"], max_bytes=4 * ((JOURNAL_BYTES + 2) // 3))
    receipt = decode_bytes(packet["receipt"], max_bytes=4 * ((COMPACT_BYTES + 2) // 3))
    successor = (packet["lease_outpoint"], packet["funding"]) if schema == COMPACT_SUCCESSOR_SCHEMA else None
    result = verify_selected_delivery(config, chain, feed, pins, journal, receipt,
                                      packet["anchors"], packet["opening"], packet["coverage"], successor=successor)
    for key in ("settled_at", "creation_block_omitted", "receipt_verification_ms"):
        result.pop(key)
    return result
