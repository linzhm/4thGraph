"""Follow an established YNS lease through ordinary BSV P2PK transfers."""

from dataclasses import dataclass, replace
from hashlib import sha256
import re
from struct import pack

from yns_bsv_coverage import MAX_VOUT, REQUEST_SCHEMA, _checkout_operation, _hash_bytes, verify_coverage
from yns_fourthgraph import _backend, _fields, _hex, _integer, build


PROFILE = "yns.bsv-p2pk-transfer/1"
MARKER_ID = b"YNST\x01"
TRANSFER_COMMITMENT_DOMAIN = b"yns/bsv-p2pk-transfer/1\x00"
MAX_GENERATION = (1 << 64) - 1
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def _digest_bytes(name, value):
    digest = _hex(name, value)
    if len(digest) != 32:
        raise ValueError(f"{name} must be 32 bytes")
    return digest


def _positive(name, value, maximum):
    value = _integer(name, value, maximum)
    if value == 0:
        raise ValueError(f"{name} must be positive")
    return value


@dataclass(frozen=True)
class _Lease:
    namespace: bytes
    name: str
    generation: int
    expiry_height: int
    zone_root: bytes
    owner: bytes
    txid: bytes
    vout: int
    satoshis: int

    @classmethod
    def parse(cls, lease, is_public_key, max_money):
        _fields(
            "established lease", lease,
            ("namespace", "name", "generation", "expiry_height", "zone_root", "owner", "outpoint", "satoshis"),
        )
        name = lease["name"]
        if not isinstance(name, str) or len(name) > 253 or not all(LABEL.fullmatch(label) for label in name.split(".")):
            raise ValueError("name must use canonical lowercase labels")
        owner = _hex("lease owner", lease["owner"])
        if not is_public_key(owner):
            raise ValueError("lease owner must be a valid compressed secp256k1 public key")
        outpoint = _fields("lease outpoint", lease["outpoint"], ("txid", "vout"))
        txid = _hash_bytes("lease transaction ID", outpoint["txid"])
        vout = _integer("lease vout", outpoint["vout"], MAX_VOUT)
        if txid == bytes(32) and vout == MAX_VOUT:
            raise ValueError("the coinbase null outpoint cannot identify an established lease")
        return cls(
            _digest_bytes("namespace", lease["namespace"]),
            name,
            _positive("generation", lease["generation"], MAX_GENERATION),
            _positive("expiry height", lease["expiry_height"], MAX_VOUT),
            _digest_bytes("zone root", lease["zone_root"]),
            owner, txid, vout,
            _positive("lease satoshis", lease["satoshis"], max_money),
        )

    def outpoint(self):
        return {"txid": self.txid[::-1].hex(), "vout": self.vout}

    def record(self):
        return {
            "namespace": self.namespace.hex(),
            "name": self.name,
            "generation": self.generation,
            "expiry_height": self.expiry_height,
            "zone_root": self.zone_root.hex(),
            "owner": self.owner.hex(),
            "outpoint": self.outpoint(),
            "satoshis": self.satoshis,
        }

    def marker(self, next_owner, push):
        name = self.name.encode("ascii")
        commitment = sha256(b"".join((
            TRANSFER_COMMITMENT_DOMAIN, self.namespace, bytes([len(name)]), name,
            pack("<QI", self.generation, self.expiry_height), self.zone_root,
            self.txid, pack("<IQ", self.vout, self.satoshis), self.owner, next_owner,
        ))).digest()
        return b"\x00\x6a" + push(MARKER_ID + commitment)


@_checkout_operation
def build_transfer(lease, previous_transaction_hex, next_owner, checkout, *, funding=(),
                   fee_satoshis, change_script_hex):
    """Build an unsigned transfer funded by separate ordinary BSV inputs."""
    tx_api, payments, script = _backend(checkout, ("transaction", "native_payments", "script"))
    lease = _Lease.parse(lease, script.is_compressed_public_key, tx_api.MAX_MONEY)
    next_owner = _hex("next owner", next_owner)
    if next_owner == lease.owner:
        raise ValueError("a transfer must change the owner")
    new_lock = payments.p2pk_lock(next_owner)
    parent = tx_api.Transaction.parse(_hex("previous transaction", previous_transaction_hex))
    if parent.txid_wire() != lease.txid or lease.vout >= len(parent.outputs):
        raise ValueError("previous transaction does not contain the established lease outpoint")
    old_output = parent.outputs[lease.vout]
    if old_output.script != payments.p2pk_lock(lease.owner) or old_output.value != lease.satoshis:
        raise ValueError("established lease value or P2PK script does not match the previous output")

    intent = {
        "inputs": [{"previous_transaction_hex": previous_transaction_hex, "vout": lease.vout}, *funding],
        "outputs": [
            {"satoshis": lease.satoshis, "script_hex": new_lock.hex()},
            {"satoshis": 0, "script_hex": lease.marker(next_owner, script.push).hex()},
        ],
        "change": {"fee_satoshis": fee_satoshis, "script_hex": change_script_hex},
    }
    return {"profile": PROFILE, "intent": intent, "candidate": build(intent, checkout)}


def _valid_owner_authorization(lease, transaction, tx_api, old_script):
    signature_push = transaction.inputs[0].script
    sighash = tx_api.SIGHASH_ALL | tx_api.FORKID
    if not (9 <= len(signature_push) <= 74
            and signature_push[0] == len(signature_push) - 1
            and signature_push[-1] == sighash):
        return False

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    from cryptography.hazmat.primitives.hashes import SHA256

    digest = tx_api.hash256(tx_api.preimage_forkid(transaction, 0, lease.satoshis, old_script, sighash))
    public_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), lease.owner)
    try:
        public_key.verify(signature_push[1:-1], digest, ec.ECDSA(utils.Prehashed(SHA256())))
    except (InvalidSignature, ValueError):
        return False
    return True


def _successor(lease, transaction, matches, height, tx_api, payments, script):
    if height >= lease.expiry_height:
        return None, "lease_expired_at_spend"
    if matches != [0] or len({txin.outpoint() for txin in transaction.inputs}) != len(transaction.inputs):
        return None, "unexpected_lease_input"
    if len(transaction.outputs) < 2:
        return None, "missing_transfer_outputs"
    carrier, marker = transaction.outputs[:2]
    new_script = carrier.script
    next_owner = new_script[1:-1]
    if (carrier.value != lease.satoshis or next_owner == lease.owner
            or not script.is_compressed_public_key(next_owner)
            or new_script != payments.p2pk_lock(next_owner)):
        return None, "invalid_successor_output"
    if marker.value != 0 or marker.script != lease.marker(next_owner, script.push):
        return None, "transfer_marker_mismatch"
    if not _valid_owner_authorization(lease, transaction, tx_api, payments.p2pk_lock(lease.owner)):
        return None, "invalid_owner_authorization"
    return replace(lease, owner=next_owner, txid=transaction.txid_wire(), vout=0), None


@_checkout_operation
def replay_transfers(lease, blocks, checkout, *, checkpoint, target, transaction_counts):
    """Replay a transfer profile from a caller-certified BSV lease checkpoint.

    The caller independently establishes the live lease, its exact P2PK
    prevout and the accepted chain view. The coverage adapter authenticates
    ordered transactions relative to caller-selected linked headers and
    counts. Replay verifies the watched P2PK authorization and marker. Any
    consumption without a qualified successor ends this lease lineage.
    The marker is an application rule. BSV Script authorizes the P2PK spend.
    """
    tx_api, payments, script = _backend(checkout, ("transaction", "native_payments", "script"))
    active = _Lease.parse(lease, script.is_compressed_public_key, tx_api.MAX_MONEY)
    _fields("lease checkpoint", checkpoint, ("block_hash", "height"))
    height = _integer("checkpoint height", checkpoint["height"], MAX_VOUT)
    if height >= active.expiry_height:
        raise ValueError("the established lease must be live at the checkpoint")
    coverage = verify_coverage(
        {"schema": REQUEST_SCHEMA, "blocks": blocks, "tracked_outpoints": [active.outpoint()]},
        checkout, target=target, transaction_counts=transaction_counts, anchor=checkpoint["block_hash"],
    )
    target_height = _integer("target height", height + len(blocks), MAX_VOUT)

    events = []
    spent = set()
    if coverage["spends"]:
        for height, (block, covered) in enumerate(zip(blocks, coverage["blocks"], strict=True), height + 1):
            for tx_index, raw in enumerate(block["transactions"]):
                transaction = tx_api.Transaction.parse(bytes.fromhex(raw))
                inputs = [item.outpoint() for item in transaction.inputs]
                if spent.intersection(inputs):
                    raise ValueError("the selected range repeats a tracked lease spend")
                if active is None:
                    continue
                previous = active
                key = previous.txid + pack("<I", previous.vout)
                matches = [index for index, outpoint in enumerate(inputs) if outpoint == key]
                if not matches:
                    continue
                spent.add(key)
                active, reason = _successor(previous, transaction, matches, height, tx_api, payments, script)
                events.append({
                    "block_hash": covered["block_hash"],
                    "height": height,
                    "transaction_index": tx_index,
                    "spending_txid": transaction.txid(),
                    "previous_outpoint": previous.outpoint(),
                    "status": "transferred" if active is not None else "spent_without_successor",
                    "successor_outpoint": active.outpoint() if active is not None else None,
                    "reason": reason,
                })
    if active is None:
        status = "spent_without_successor"
    else:
        status = "current" if target_height < active.expiry_height else "expired"
    return {
        "profile": PROFILE,
        "scope": "p2pk-lease-transfer-on-caller-selected-blocks",
        "target": coverage["target"],
        "target_height": target_height,
        "status": status,
        "lease": None if active is None else active.record(),
        "events": events,
        "coverage": coverage,
    }
