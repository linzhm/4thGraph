#!/usr/bin/env python3
"""Exercise a separate fee input and probe relative sequence on SV Node."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

from cryptography.hazmat.primitives.asymmetric import ec

from dleq_spend import push
from e02_covenant import SEQUENCE, SIGHASH, locking_script, output_bytes, template_guard
from setup_race import SATOSHIS, Spend, address, check, h256, isolated_node, p2pkh, pubkey, signature, sized

STATE = 102_000
SPONSOR = 4_000
CONTROL = 21_000


def multi_input(inputs, outputs, unlocks=None, locktime=0):
    """Compute both exact BIP143 preimages, or serialize all unlocking scripts."""
    version = struct.pack("<I", 2)
    tail = struct.pack("<I", locktime)
    components = [tx.components() for tx in inputs]
    prevouts = h256(b"".join(previous for previous, _, _ in components))
    sequences = h256(b"".join(sequence for _, sequence, _ in components))
    output_data = output_bytes(outputs)
    if unlocks is None:
        return [
            version + prevouts + sequences + previous + sized(tx.locking) +
            struct.pack("<Q", tx.amount) + sequence + h256(output_data) + tail + struct.pack("<I", SIGHASH)
            for tx, (previous, sequence, _) in zip(inputs, components, strict=True)
        ]
    inputs_data = b"".join(previous + sized(unlock) + sequence for
                           (previous, sequence, _), unlock in zip(components, unlocks, strict=True))
    raw = version + bytes([len(inputs)]) + inputs_data + bytes([len(outputs)]) + output_data + tail
    return {"txid": h256(raw)[::-1].hex(), "raw": raw.hex(), "bytes": len(raw)}


def run(rpc, node):
    mint = ec.generate_private_key(ec.SECP256K1())
    sponsor = ec.generate_private_key(ec.SECP256K1())
    payees = [p2pkh(ec.generate_private_key(ec.SECP256K1())) for _ in range(3)]
    payouts = ((40_000, payees[0]), (62_000, payees[1]))
    sponsor_script = p2pkh(sponsor)
    event = b"synthetic E02 exact-output fee sponsorship"
    guard = template_guard(STATE, payouts, 0)
    lock = locking_script(event, guard)
    mine_to = address(mint)
    root = rpc("generatetoaddress", 101, mine_to)[0]
    coinbase = rpc("getrawtransaction", rpc("getblock", root, 1)["tx"][0], 1)
    amount = int(coinbase["vout"][0]["value"] * SATOSHIS)
    fund = Spend(coinbase["txid"], 0, amount, p2pkh(mint),
                 ((STATE, lock), (SPONSOR, sponsor_script), (CONTROL, p2pkh(mint)),
                  (amount - STATE - SPONSOR - CONTROL - 2_000, p2pkh(mint))))
    funded = fund.entry(signature(mint, fund.digest()) + sized(pubkey(mint)))
    cases = {}

    def submit(label, candidate, reject=None):
        answer = rpc("sendrawtransaction", raw=candidate["raw"], observe=True)
        cases[label] = {**candidate, **answer, "submission_height": rpc("getblockcount")}
        if reject:
            check(not answer["rpc_ok"] and reject in answer["response"], (label, answer))
        else:
            check(answer["rpc_ok"] and answer["response"] == candidate["txid"], (label, answer))

    def mine():
        return rpc("getblock", rpc("generatetoaddress", 1, mine_to)[0], 1)

    def confirm(label, block, outputs):
        entry = cases[label]
        check(entry["txid"] in block["tx"], (label, "expected confirmed tx missing"))
        decoded = rpc("getrawtransaction", entry["txid"], 1)
        actual = [(int(item["value"] * SATOSHIS), item["scriptPubKey"]["hex"]) for item in decoded["vout"]]
        check(actual == [(value, script.hex()) for value, script in outputs], (label, actual))
        entry.update(height=block["height"], block=block["hash"], merkle_root=block["merkleroot"], outputs=actual)

    submit("fund", funded)
    parent = mine()
    confirm("fund", parent, fund.outputs)

    state = Spend(funded["txid"], 0, STATE, guard, payouts, sequence=SEQUENCE)
    fee = Spend(funded["txid"], 1, SPONSOR, sponsor_script, payouts)
    inputs = (state, fee)
    expected_preimage = multi_input(inputs, payouts)[0]

    def candidate(outputs, claimed=None):
        actual_preimage, fee_preimage = multi_input(inputs, outputs)
        owner_proof = push(actual_preimage if claimed is None else claimed) + push(event)
        sponsor_proof = signature(sponsor, h256(fee_preimage)) + sized(pubkey(sponsor))
        return multi_input(inputs, outputs, (owner_proof, sponsor_proof))

    redirected = ((40_000, payees[0]), (62_000, payees[2]))
    submit("sponsor_signed_changed_payee", candidate(redirected), "OP_EQUALVERIFY")
    submit("sponsor_signed_with_forged_preimage", candidate(redirected, expected_preimage), "OP_CHECKSIGVERIFY")
    submit("sponsor_signed_extra_change", candidate(payouts + ((1000, sponsor_script),)), "OP_EQUALVERIFY")
    submit("sponsored", candidate(payouts))

    relative_control = Spend(funded["txid"], 2, CONTROL, p2pkh(mint),
                             ((CONTROL - 1000, p2pkh(mint)),), sequence=5)
    submit("relative_sequence_five",
           relative_control.entry(signature(mint, relative_control.digest()) + sized(pubkey(mint))))
    child = mine()
    confirm("sponsored", child, payouts)
    confirm("relative_sequence_five", child, relative_control.outputs)
    check(child["height"] < parent["height"] + relative_control.sequence,
          "relative-sequence probe did not exercise the early window")
    return {
        "profile": "poker-fixed-outputs-sponsored-fee-v1", "node": node,
        "lock_sha256": sha256(lock).hexdigest(), "lock_bytes": len(lock),
        "coinbase": {"raw": coinbase["hex"], "txid": coinbase["txid"], "block": root},
        "stake_satoshis": STATE, "separate_fee_satoshis": SPONSOR,
        "relative_sequence_control": {"parent_height": parent["height"],
                                      "child_height": child["height"], "nLockTime": 0, "nSequence": 5},
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    with isolated_node() as (rpc, node):
        result = run(rpc, node)
    directory = Path(__file__).parent
    result["source_sha256"] = {name: sha256((directory / name).read_bytes()).hexdigest() for name in
                              ("fee_covenant.py", "e02_covenant.py", "dleq_spend.py", "setup_race.py", "e02_cashflow.py")}
    with args.evidence.open("x") as output:
        json.dump(result, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
