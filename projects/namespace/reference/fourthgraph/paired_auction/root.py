"""Construct fixed pay/g1 Root, Free and OPEN transactions without owner signatures."""

import argparse
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

from replay import PairState, SECP256K1_ORDER, SIGHASH, _key, compile_pair


SOURCE = Path(__file__).resolve().parents[3] / "forth" / "root.fth"


@dataclass(frozen=True)
class RootTemplate:
    pair: object
    root_lock: bytes
    free_lock: bytes
    root_amount: int
    round_domain: bytes
    minimum_price: int

    def allocate(self, parent, vout=0):
        tx = self.pair.tx
        return tx.Transaction(
            (tx.Input(parent.txid_wire(), vout),),
            (tx.Output(self.pair.credential_amount, self.free_lock),),
        )

    def allocation_witness(self, candidate, parent):
        actual = candidate.inputs[0]
        output = parent.outputs[actual.vout]
        if actual.txid != parent.txid_wire() or output.script != self.root_lock:
            raise ValueError("allocation requires the actual Root prevout")
        preimage = self.pair.tx.preimage_forkid(candidate, 0, output.value, output.script, SIGHASH)
        return candidate.with_script(0, self.pair.script.push(preimage))

    def first_state(self, free, leader, zone, price, *, vout=0):
        outpoint = self.pair.tx.Input(free.txid_wire(), vout).outpoint()
        return PairState(sha256(self.round_domain + outpoint).digest(), leader, zone, price)

    def opening(self, free, funding, state, *, free_vout=0, funding_vout=0):
        tx = self.pair.tx
        return tx.Transaction(
            (tx.Input(free.txid_wire(), free_vout), tx.Input(funding.txid_wire(), funding_vout)),
            self.pair.pair_outputs(state),
        )

    def opening_witness(self, candidate, free, funding, signer, state, *, code=None):
        tx = self.pair.tx
        free_input, funding_input = candidate.inputs[:2]
        if free_input.txid != free.txid_wire() or funding_input.txid != funding.txid_wire():
            raise ValueError("opening witnesses require the actual parent transactions")
        output = free.outputs[free_input.vout]
        original_funding = funding.outputs[funding_input.vout]
        preimage = tx.preimage_forkid(candidate, 0, output.value, output.script, SIGHASH)
        funding_preimage = tx.preimage_forkid(candidate, 1, original_funding.value, original_funding.script, SIGHASH)
        signature = signer.sign(
            tx.hash256(funding_preimage),
            ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True),
        )
        r, s = utils.decode_dss_signature(signature)
        der = utils.encode_dss_signature(r, min(s, SECP256K1_ORDER - s))
        incoming = (funding_input.outpoint(), state.next_fields(), self.pair.code if code is None else code, preimage)
        witness = b"".join(self.pair.script.push(item) for item in incoming)
        return candidate.with_script(0, witness).with_script(1, self.pair.script.push(der + bytes([SIGHASH])))


def compile_root(checkout, *, chain_id, payout_hash, minimum_price=10_000, allocation_fee=1_000,
                 close_height=110, expiry_height=210, lease_amount=17_000, lease_code=None,
                 credential_amount=20_000):
    pair = compile_pair(checkout, payout_hash=payout_hash, close_height=close_height,
                        expiry_height=expiry_height, lease_amount=lease_amount, lease_code=lease_code,
                        credential_amount=credential_amount)
    from fourthgraph.compiler.script.builder import ScriptBuilder

    root_amount = pair.credential_amount + allocation_fee
    if len(chain_id) != 32 or not 0 < root_amount <= pair.tx.MAX_MONEY or allocation_fee <= 0:
        raise ValueError("invalid chain identifier or allocation reserve")
    if not 0 < minimum_price <= pair.tx.MAX_MONEY - pair.credential_amount:
        raise ValueError("invalid opening price floor")
    code_hash = sha256(pair.code).digest()
    minimum = minimum_price.to_bytes(8, "little")
    round_domain = sha256(b"YNS pair fixed pay/g1 v1\x00" + chain_id + code_hash + minimum).digest()
    bindings = {
        "root-amount": root_amount.to_bytes(8, "little"),
        "credential-amount": pair.credential_amount.to_bytes(8, "little"),
        "free-outputs": bytes(32),
        "round-domain": round_domain,
        "pair-code-hash": code_hash,
        "minimum-price": minimum,
    }
    free_lock = ScriptBuilder.from_file(SOURCE, bindings=bindings).emit("open-auction", b"")
    bindings["free-outputs"] = pair.tx.hash256(pair.tx.Output(pair.credential_amount, free_lock).serialize())
    root_lock = ScriptBuilder.from_file(SOURCE, bindings=bindings).emit("allocate", b"")
    return RootTemplate(pair, root_lock, free_lock, root_amount, round_domain, minimum_price)


def replay(checkout):
    bidder, bidder_pub, bidder_hash = _key(42)
    _, _, payout = _key(43)
    program = compile_root(checkout, chain_id=sha256(b"YNS synthetic chain").digest(), payout_hash=payout)
    from fourthgraph.bsv.spend_validation import validate_spend

    pair = program.pair
    tx = pair.tx
    root = tx.Transaction((tx.Input(b"\x31" * 32, 1),), (tx.Output(program.root_amount, program.root_lock),))
    funding = tx.Transaction((tx.Input(b"\x32" * 32, 1),), (tx.Output(13_000, pair.payments.p2pk_lock(bidder_pub)),))
    allocate = program.allocate(root)
    free = program.allocation_witness(allocate, root)
    state = program.first_state(free, bidder_hash, sha256(b"initial zone").digest(), 12_000)
    opening = program.opening(free, funding, state)
    cases = []

    def check(name, signed, parents, expected):
        raw = signed.serialize()
        receipt = validate_spend({
            "schema": "4thgraph.spend-request/1", "transaction_hex": raw.hex(),
            "parents": [parent.serialize().hex() for parent in parents],
            "utxo_heights": [3] * len(signed.inputs), "spend_height": 4, "activation_height": 2,
        })
        cases.append({"name": name, "expected": expected, "bytes": len(raw), "receipt": receipt,
                      "transaction_hex": raw.hex(), "matches": receipt["status"] == expected})

    check("root_creates_exact_free", free, (root,), "accepted")
    wrong_free = replace(allocate, outputs=(tx.Output(pair.credential_amount, b"\x51"),))
    check("wrong_free_lock", program.allocation_witness(wrong_free, root), (root,), "rejected")
    extra_root = replace(allocate, outputs=allocate.outputs + (tx.Output(1, b"\x51"),))
    check("extra_root_output", program.allocation_witness(extra_root, root), (root,), "rejected")
    check("free_creates_exact_pair", program.opening_witness(opening, free, funding, bidder, state),
          (free, funding), "accepted")
    counterfeit_round = replace(state, round_id=sha256(b"copied round id").digest())
    bad_round = replace(opening, outputs=pair.pair_outputs(counterfeit_round))
    check("wrong_round", program.opening_witness(bad_round, free, funding, bidder, counterfeit_round),
          (free, funding), "rejected")
    cheap = replace(state, price=program.minimum_price - 1)
    below_floor = replace(opening, outputs=pair.pair_outputs(cheap))
    check("below_opening_floor", program.opening_witness(below_floor, free, funding, bidder, cheap),
          (free, funding), "rejected")
    check("swapped_pair_roles", program.opening_witness(replace(opening, outputs=opening.outputs[::-1]),
          free, funding, bidder, state), (free, funding), "rejected")
    check("wrong_pair_code", program.opening_witness(opening, free, funding, bidder, state, code=pair.code + b"\x61"),
          (free, funding), "rejected")
    return {"scope": "fixed-slot synthetic Root and OPEN Script replay", "root_lock_bytes": len(program.root_lock),
            "free_lock_bytes": len(program.free_lock), "cases": cases,
            "passed": all(case["matches"] for case in cases)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", type=Path, required=True)
    report = replay(parser.parse_args().fourthgraph)
    print(json.dumps(report, indent=2))
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
