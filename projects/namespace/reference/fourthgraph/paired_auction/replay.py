"""Build and evaluate paired auction transactions from a synthetic funded anchor."""

import argparse
from dataclasses import dataclass, replace
from hashlib import new, sha256
import json
from pathlib import Path
import sys

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils


YNS_ROOT = Path(__file__).resolve().parents[2]
SOURCE = YNS_ROOT.parent / "forth" / "paired.fth"
LEASE_SOURCE = SOURCE.with_name("paired-lease.fth")
SIGHASH = 0x41
NONFINAL = 0xFFFFFFFE
SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def funding_witness(signer, digest, sighash, push):
    signature = signer.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True))
    r, s = utils.decode_dss_signature(signature)
    der = utils.encode_dss_signature(r, min(s, SECP256K1_ORDER - s))
    return push(der + bytes([sighash]))


@dataclass(frozen=True)
class PairState:
    round_id: bytes
    leader: bytes
    zone: bytes
    price: int

    def __post_init__(self):
        if len(self.round_id) != 32 or len(self.leader) != 20 or len(self.zone) != 32:
            raise ValueError("expected round and Zone digests and 20-byte leader hash")
        if type(self.price) is not int or not 0 < self.price <= 2_100_000_000_000_000:
            raise ValueError("invalid auction price")

    def next_fields(self):
        return self.leader + self.zone + self.price.to_bytes(8, "little")

    def locking_fields(self, role):
        return bytes([role]) + self.round_id + self.next_fields()


@dataclass(frozen=True)
class PairTemplate:
    tx: object
    payments: object
    script: object
    code: bytes
    close_height: int
    expiry_height: int
    credential_amount: int
    lease_amount: int
    payout_hash: bytes
    lease_code: bytes | None = None

    def pair_outputs(self, state):
        def lock(role):
            return self.script.push(state.locking_fields(role)) + b"\xab" + self.code

        return self.tx.Output(self.credential_amount, lock(0)), self.tx.Output(state.price, lock(1))

    def bid(self, previous, funding, old_state, next_state, *, funding_vout=0):
        if next_state.round_id != old_state.round_id:
            raise ValueError("BID must remain in the same round")
        return self.tx.Transaction(
            (self.tx.Input(previous.txid_wire(), 0), self.tx.Input(previous.txid_wire(), 1),
             self.tx.Input(funding.txid_wire(), funding_vout)),
            self.pair_outputs(next_state) + (
                self.tx.Output(old_state.price, self.payments.p2pkh_lock(old_state.leader)),
            ),
        )

    def settlement(self, previous, state):
        expiry = self.expiry_height.to_bytes(4, "little")
        payout = self.tx.Output(state.price, self.payments.p2pkh_lock(self.payout_hash))
        if self.lease_code is None:
            metadata = b"YNSP\x01" + state.round_id + state.zone + expiry
            delivered = self.tx.Output(self.lease_amount, self.payments.p2pkh_lock(state.leader))
            outputs = (delivered, payout, self.tx.Output(0, b"\x00\x6a" + self.script.push(metadata)))
        else:
            lock = self.script.push(state.round_id + state.leader + state.zone + expiry) + b"\xab" + self.lease_code
            outputs = (self.tx.Output(self.lease_amount, lock), payout)
        return self.tx.Transaction(
            tuple(self.tx.Input(previous.txid_wire(), role, sequence=NONFINAL) for role in (0, 1)),
            outputs,
            locktime=self.close_height,
        )

    def sign(self, candidate, covenant_parents, *, next_state=None, funding=None, signer=None):
        """Build contract witnesses and, only on BID, sign the external funding input."""
        count = len(covenant_parents)
        if funding is None:
            if signer is not None or next_state is not None or len(candidate.inputs) != count:
                raise ValueError("settlement witnesses require covenant inputs only")
            funding_outpoint = b""
            next_fields = self.lease_code or b""
        else:
            if signer is None or next_state is None or len(candidate.inputs) != count + 1:
                raise ValueError("BID witnesses require a candidate state and funding signer")
            funding_outpoint = candidate.inputs[count].outpoint()
            next_fields = next_state.next_fields()
        signed = candidate
        preimages = []
        for index, parent in enumerate(covenant_parents):
            actual = candidate.inputs[index]
            if actual.txid != parent.txid_wire():
                raise ValueError("covenant input does not match supplied parent")
            amount = parent.outputs[actual.vout].value
            preimage = self.tx.preimage_forkid(candidate, index, amount, self.code, SIGHASH)
            witness = b"".join(self.script.push(value) for value in (funding_outpoint, next_fields, preimage))
            signed = signed.with_script(index, witness)
            preimages.append(preimage)
        if funding is not None:
            actual = candidate.inputs[count]
            if actual.txid != funding.txid_wire():
                raise ValueError("funding input does not match supplied parent")
            output = funding.outputs[actual.vout]
            preimage = self.tx.preimage_forkid(candidate, count, output.value, output.script, SIGHASH)
            witness = funding_witness(signer, self.tx.hash256(preimage), SIGHASH, self.script.push)
            signed = signed.with_script(count, witness)
        return signed, tuple(preimages)


def compile_pair(checkout, *, payout_hash, close_height=110, expiry_height=210,
                 credential_amount=20_000, lease_amount=19_000, lease_code=None):
    sys.path.insert(0, str(YNS_ROOT / "python"))
    from yns_fourthgraph import _backend

    tx, payments, script = _backend(checkout, ("transaction", "native_payments", "script"))
    from fourthgraph.compiler.script.builder import ScriptBuilder

    if len(payout_hash) != 20 or not 0 < close_height < expiry_height < 500_000_000:
        raise ValueError("expected payout HASH160 and increasing fixture heights")
    if not 0 < lease_amount < credential_amount <= tx.MAX_MONEY:
        raise ValueError("credential must cover the lease output and settlement fee")
    bindings = {
        "close-height": close_height.to_bytes(4, "little"),
        "expiry-height": expiry_height.to_bytes(4, "little"),
        "credential-amount": credential_amount.to_bytes(8, "little"),
        "lease-amount": lease_amount.to_bytes(8, "little"),
        "payout-hash": payout_hash,
    }
    source, entry = SOURCE, "paired"
    if lease_code is not None:
        if not isinstance(lease_code, bytes) or not lease_code:
            raise ValueError("invalid Lease code")
        bindings["lease-code-hash"] = sha256(lease_code).digest()
        source, entry = LEASE_SOURCE, "paired-lease"
    code = ScriptBuilder.from_file(source, bindings=bindings).emit(entry, b"")
    return PairTemplate(tx, payments, script, code, close_height, expiry_height,
                        credential_amount, lease_amount, payout_hash, lease_code)


def _key(scalar):
    signer = ec.derive_private_key(scalar, ec.SECP256K1())
    public = signer.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint,
    )
    return signer, public, new("ripemd160", sha256(public).digest()).digest()


def replay(checkout):
    # These known fixture keys must never receive live funds.
    _, _, payout = _key(1)
    bidder_one, public_one, leader_one = _key(2)
    bidder_two, public_two, leader_two = _key(3)
    _, _, original = _key(4)
    template = compile_pair(checkout, payout_hash=payout)
    from fourthgraph.bsv.spend_validation import validate_spend
    from yns_fourthgraph import FOURTHGRAPH_REVISION

    tx = template.tx
    round_id = sha256(b"YNS synthetic paired auction fixture").digest()
    initial = PairState(round_id, original, sha256(b"initial zone").digest(), 100_001)
    state_one = PairState(round_id, leader_one, sha256(b"first bidder zone").digest(), 110_002)
    state_two = PairState(round_id, leader_two, sha256(b"second bidder zone").digest(), 121_003)
    anchor = tx.Transaction((tx.Input(b"\x10" * 32, 0),), template.pair_outputs(initial))
    funding_one = tx.Transaction(
        (tx.Input(b"\x20" * 32, 0),),
        (tx.Output(state_one.price + 10_000, template.payments.p2pk_lock(public_one)),),
    )
    funding_two = tx.Transaction(
        (tx.Input(b"\x30" * 32, 0),),
        (tx.Output(state_two.price + 10_000, template.payments.p2pk_lock(public_two)),),
    )
    results = []

    def run(name, candidate, parents, expected, *, height=112, next_state=None, funding=None, signer=None):
        signed, preimages = template.sign(candidate, parents, next_state=next_state, funding=funding, signer=signer)
        actual_parents = parents if funding is None else (*parents, funding)
        raw = signed.serialize()
        request = {
            "schema": "4thgraph.spend-request/1",
            "transaction_hex": raw.hex(),
            "parents": list(dict.fromkeys(parent.serialize().hex() for parent in actual_parents)),
            "utxo_heights": [height - 1] * len(actual_parents),
            "spend_height": height,
            "activation_height": 2,
        }
        receipt = validate_spend(request)
        results.append({
            "case": name, "expected": expected, "status": receipt["status"], "receipt": receipt,
            "request": request, "txid": signed.txid(), "wire_bytes": len(raw),
            "covenant_preimage_bytes": [len(value) for value in preimages],
            "covenant_witness_bytes": [len(item.script) for item in signed.inputs[:len(parents)]],
        })
        return signed

    first = template.bid(anchor, funding_one, initial, state_one)
    first_signed = run(
        "first_exact_raise", first, (anchor, anchor), "accepted",
        height=105, next_state=state_one, funding=funding_one, signer=bidder_one,
    )
    second = template.bid(first_signed, funding_two, state_one, state_two)
    second_signed = run(
        "second_exact_raise", second, (first_signed, first_signed), "accepted",
        height=106, next_state=state_two, funding=funding_two, signer=bidder_two,
    )
    terminal = template.settlement(second_signed, state_two)
    pair = (second_signed, second_signed)
    run("settles_without_cooperating_signature", terminal, pair, "accepted")

    refund = replace(first.outputs[2], value=first.outputs[2].value - 1)
    run("incorrect_previous_refund", replace(first, outputs=first.outputs[:2] + (refund,)),
        (anchor, anchor), "rejected", height=105, next_state=state_one, funding=funding_one, signer=bidder_one)
    foreign = tx.Transaction((tx.Input(b"\x40" * 32, 0),), template.pair_outputs(state_two))
    mixed = replace(terminal, inputs=(terminal.inputs[0], replace(terminal.inputs[1], txid=foreign.txid_wire())))
    run("cross_parent_pair", mixed, (second_signed, foreign), "rejected")
    run("missing_auction_input", replace(terminal, inputs=terminal.inputs[:1]), pair[:1], "rejected")
    run("swapped_roles", replace(terminal, inputs=terminal.inputs[::-1]), pair, "rejected")

    lease, payout_output, marker = terminal.outputs
    for name, outputs in (
        ("wrong_winner", (replace(lease, script=template.payments.p2pkh_lock(leader_one)), payout_output, marker)),
        ("wrong_issuer_payout", (lease, replace(payout_output, value=state_two.price - 1), marker)),
        ("wrong_issuer_recipient", (lease, replace(payout_output, script=lease.script), marker)),
        ("wrong_lease_amount", (replace(lease, value=template.lease_amount - 1), payout_output, marker)),
        ("swapped_ordered_outputs", (payout_output, lease, marker)),
        ("wrong_zone", (lease, payout_output, replace(marker, script=marker.script[:40] + bytes(32) + marker.script[72:]))),
        ("wrong_expiry", (lease, payout_output, replace(marker, script=marker.script[:-4] + bytes(4)))),
        ("extra_output", terminal.outputs + (tx.Output(1, lease.script),)),
    ):
        run(name, replace(terminal, outputs=outputs), pair, "rejected")
    run("wrong_close_locktime", replace(terminal, locktime=template.close_height - 1), pair, "rejected")
    run("final_sequence", replace(terminal, inputs=tuple(replace(item, sequence=0xFFFFFFFF)
                                                          for item in terminal.inputs)), pair, "rejected")

    return {
        "schema": "yns.paired-auction-replay/1",
        "scope": "synthetic paired anchor; offline BID and settlement Script evaluation",
        "fourthgraph_revision": FOURTHGRAPH_REVISION,
        "paired_source_sha256": sha256(SOURCE.read_bytes()).hexdigest(),
        "settlement_source_sha256": sha256(SOURCE.with_name("settlement.fth").read_bytes()).hexdigest(),
        "code_sha256": sha256(template.code).hexdigest(),
        "code_bytes": len(template.code),
        "lock_bytes": len(anchor.outputs[0].script),
        "cases": results,
        "passed": all(item["status"] == item["expected"] for item in results),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", required=True, type=Path, help="clean pinned 4thGraph checkout")
    args = parser.parse_args()
    try:
        result = replay(args.fourthgraph)
    except (ImportError, OSError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    print(json.dumps(result, indent=2))
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
