"""Materialize or fund a P2PK-R1 example for both BIP143 and Chronicle OTDA."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path

from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.otda_reconstruction import Reconstruction
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.replay.workflow import Replay, SOURCE as FUNDING_COIN
from fourthgraph.workflow.protocol import FLAG, UTXO
from payment import unlock
from replay_r1 import FIXTURE
from signature import authorization
from test_payment import fixture_signature, signer
from tx_engine import Tx


RELEASE = Path(__file__).resolve().parents[1] / "versions" / "v0.1.0"
SAMPLE = RELEASE / "fixtures" / "payment-sample.json"
MODES = {"bip143-all": 0x41, "chronicle-otda-all": 0x61}


def materialize(sample, lock):
    if sample["lock_sha256"] != sha256(lock).hexdigest():
        raise ValueError("sample lock differs from the archived lock")
    funding = sample["funding"]
    parent = funding["input"]
    version = sample["transaction_version"]
    deposit = Transaction(
        (Input(bytes.fromhex(parent["txid"])[::-1], parent["vout"], bytes.fromhex(parent["unlock_hex"])),),
        (Output(funding["satoshis_per_output"], lock),) * len(MODES),
        version=version,
    )
    if deposit.txid() != funding["txid"]:
        raise ValueError("sample funding transaction does not match its recorded txid")
    if sample["payments"].keys() != MODES.keys():
        raise ValueError("expected one BIP143 ALL and one OTDA ALL payment")
    payments = {}
    for vout, (name, flag) in enumerate(MODES.items()):
        row = sample["payments"][name]
        if (row["funding_vout"], row["sighash"]) != (vout, f"{flag:02x}"):
            raise ValueError(f"incorrect outpoint or sighash for {name}")
        tx = Transaction(
            (Input(deposit.txid_wire(), vout, bytes.fromhex(row["unlock_hex"])),),
            (Output(row["output_satoshis"], lock),), version=version,
        )
        if (tx.txid(), len(tx.serialize())) != (row["txid"], row["bytes"]):
            raise ValueError(f"sample payment bytes differ for {name}")
        payments[name] = tx
    return deposit, payments


def verify(node, sample, lock):
    deposit, payments = materialize(sample, lock)
    activation = sample["chronicle_activation_height"]
    result = {}
    for name, flag in MODES.items():
        tx = payments[name]
        row = sample["payments"][name]
        script_sig = tx.inputs[0].script
        auth = authorization(Tx.parse(tx.serialize()), 0, deposit.outputs[row["funding_vout"]].value, flag)
        main, alt = evaluate(script_sig)
        if len(main) != 4 or alt or main[0] != auth.preimage or main[-1]:
            raise ValueError(f"{name} witness does not reconstruct the authorized preimage")
        packed = not script_sig.startswith(push(auth.preimage))
        if packed != bool(flag & 0x20):
            raise ValueError(f"{name} does not use the expected preimage encoding")

        contexts = {
            "before_chronicle": (tx, activation - 1, activation - 1, flag == 0x41),
            "after_chronicle": (tx, row["block_height"], sample["funding"]["block_height"], True),
            "modified_locktime": (replace(tx, locktime=1), row["block_height"],
                                  sample["funding"]["block_height"], False),
        }
        for label, (candidate, height, utxo_height, expected) in contexts.items():
            context = dict(spend_height=height, activation_height=activation, utxo_heights=(utxo_height,))
            try:
                validate_at_heights(candidate, (deposit,), **context)
            except (RuntimeError, ValueError):
                actual = False
            else:
                actual = True
            if actual != expected:
                raise ValueError(f"unexpected chain-gang verdict for {name} / {label}")
            if node is not None and node.verdicts(candidate, (deposit,), **context, timeout_us=50_000) != [expected]:
                raise ValueError(f"unexpected BSV Node verdict for {name} / {label}")
        result[name] = {
            "sighash": row["sighash"], "txid": row["txid"], "bytes": row["bytes"],
            "unlock_bytes": len(script_sig), "preimage_bytes": len(auth.preimage),
            "packed_preimage": packed, "accepted_before_chronicle": flag == 0x41,
            "accepted_after_chronicle": True, "changed_locktime_rejected": True,
        }
    return deposit, payments, result


def mine(node, lock):
    if node is None or node.call("getblockcount", []) or node.call("getconnectioncount", []):
        raise ValueError("--mine requires a fresh peerless regtest")
    activation = int(os.environ["SCRIPT_LAB_CHRONICLE_HEIGHT"])
    replay = Replay(node, 0, "chronicle-v2", activation)
    version = FIXTURE["transaction_version"]
    funding_amount = FIXTURE["funding_satoshis_per_output"]
    payment_amount = FIXTURE["payment_satoshis_per_output"]
    key, public, _ = signer(FIXTURE["test_owner_scalars"][0])  # Public test key only.
    constructor = bytes.fromhex((RELEASE / "otda-constructor.hex").read_text())
    pattern = Reconstruction(constructor, (lock,), ())
    bootstrap = replay.fund(1)
    root = UTXO(bootstrap, 0)
    deposit = Transaction((Input(root.outpoint.txid, root.outpoint.vout),),
                          (Output(funding_amount, lock),) * len(MODES), version=version)
    deposit = FUNDING_COIN.unlock(deposit, 0, bootstrap, FLAG, None)
    funded = replay.record(deposit, (root,))
    payments = {}
    for vout, (name, flag) in enumerate(MODES.items()):
        unsigned = Transaction((Input(deposit.txid_wire(), vout),),
                               (Output(payment_amount, lock),), version=version)
        tx = unlock(unsigned, 0, funding_amount, flag, lambda digest: fixture_signature(key, digest), (pattern,))
        replay.record(replace(tx, locktime=1), (UTXO(deposit, vout),), expected=False)
        receipt = replay.record(tx, (UTXO(deposit, vout),))
        payments[name] = {
            "sighash": f"{flag:02x}", "funding_vout": vout, "output_satoshis": payment_amount,
            "unlock_hex": tx.inputs[0].script.hex(), "txid": tx.txid(), "bytes": receipt["bytes"],
            "block_height": receipt["validation_context"]["spend_height"],
        }
    return {
        "network": "regtest", "version": "0.1.0", "transaction_version": version,
        "chronicle_activation_height": activation, "test_public_key_hex": public.hex(),
        "lock_sha256": sha256(lock).hexdigest(),
        "funding": {
            "input": {"txid": bootstrap.txid(), "vout": root.vout, "unlock_hex": deposit.inputs[0].script.hex()},
            "satoshis_per_output": funding_amount, "txid": deposit.txid(),
            "block_height": funded["validation_context"]["spend_height"],
        },
        "payments": payments,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--mine", action="store_true", help="mine a new sample and emit the compact fixture")
    mode.add_argument("--raw", action="store_true", help="verify the archived sample and emit complete wire hex")
    args = parser.parse_args()
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError("use the pinned Chronicle-aware chain-gang")
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if "REGTEST_URL" in os.environ else None
    lock = bytes.fromhex((RELEASE / "lock.hex").read_text())
    sample = mine(node, lock) if args.mine else json.loads(SAMPLE.read_bytes())
    deposit, payments, checked = verify(node, sample, lock)
    if args.mine:
        result = sample
    else:
        result = {"lock_bytes": len(lock), "lock_sha256": sample["lock_sha256"],
                  "funding_txid": deposit.txid(), "funding_bytes": len(deposit.serialize()),
                  "payments": checked,
                  "engines": ["chain-gang", "BSV Node"] if node is not None else ["chain-gang"]}
        if args.raw:
            result["funding_hex"] = deposit.serialize().hex()
            for name, tx in payments.items():
                checked[name]["raw_hex"] = tx.serialize().hex()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
