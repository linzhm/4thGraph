"""Measure literal and reconstructed witnesses for the same two-input P-384 payment."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from cryptography.hazmat.primitives.asymmetric import ec

from fourthgraph.benchmark.validation import Node, chain_metadata, chain_verdict
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.preimage_constructor import build

from p384_payment import CURRENT_TEMPLATE, CURVE, ORDINARY_CODE, TEMPLATES, authorization, lock_for_public_key, unlocking_script
from test_p384_payment import public_key, sign_digest


SAMPLES = 11


def measure(tx, parents, node):
    samples = []
    for _ in range(SAMPLES):
        start = perf_counter_ns()
        if not chain_verdict(tx, parents):
            raise ValueError("chain-gang rejected the payment")
        samples.append(perf_counter_ns() - start)
    if node.verdicts(tx, parents, timeout_us=50000) != [True, True]:
        raise ValueError("BSV Node rejected one or more inputs")
    return {
        "witness_bytes_per_input": [len(txin.script) for txin in tx.inputs],
        "transaction_bytes": len(tx.serialize()),
        "transaction_sha256": sha256(tx.serialize()).hexdigest(),
        "chain_gang_median_ms": round(median(samples) / 1_000_000, 3),
        "bsv_node": node.version,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--template", choices=TEMPLATES, default=CURRENT_TEMPLATE)
    version = parser.parse_args().template
    project = Path(__file__).resolve().parents[1]
    layout = json.loads((project / "versions" / version / "layout.json").read_bytes())
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
    keys = [ec.derive_private_key(scalar, CURVE) for scalar in (7, 19)]
    pubs = [public_key(key) for key in keys]
    locks = [lock_for_public_key(pubkey, template=version) for pubkey in pubs]
    parents = tuple(Transaction((Input(bytes([salt]) * 32, 0),), (Output(100_000, script),), version=2)
                    for salt, script in enumerate(locks, start=0x71))
    candidate = Transaction(tuple(Input(parent.txid_wire(), 0) for parent in parents),
                            tuple(Output(99_000, script) for script in reversed(locks)), version=2)
    template = {
        "script_hex": locks[0].hex(),
        "fields": [{"offset": layout["owner_offset"], "length": layout["owner_bytes"]}],
    }
    results = {}
    for mode, flag in (("forkid-all", 0x41), ("otda-all", 0x61), ("otda-single", 0x63)):
        literal = selected = candidate
        constructors = []
        for index, (parent, pubkey, key) in enumerate(zip(parents, pubs, keys, strict=True)):
            auth = authorization(candidate, index, parent.outputs[0].value, flag)
            witness = unlocking_script(auth, pubkey, sign_digest(key, auth.checked_digest()), template=version)
            prefix = push(auth.preimage)
            if not witness.startswith(prefix):
                raise ValueError("literal witness does not start with the signing preimage")
            tail = witness[len(prefix):]
            plan = build({
                "parent_hex": parent.serialize().hex(), "transaction_hex": candidate.serialize().hex(),
                "input_index": index, "sighash": flag, "script_code_hex": ORDINARY_CODE.hex(),
                "chronicle_active": True, "templates": [template], "witness_tail_bytes": len(tail),
            })
            literal = literal.with_script(index, witness)
            selected = selected.with_script(index, bytes.fromhex(plan["program_hex"]) + tail)
            constructors.append(next(row for row in plan["candidates"] if row["name"] == plan["selected"]))
        results[mode] = {
            "literal": measure(literal, parents, node),
            "selected": measure(selected, parents, node),
            "constructors": constructors,
        }
    print(json.dumps({
        "scope": "two P-384 inputs and two P-384 outputs, post-Chronicle script verification",
        "lock_bytes": layout["lock_bytes"], "lock_sha256": layout["zero_owner_sha256"],
        "timing": {"engine": chain_metadata(), "samples_per_transaction": SAMPLES}, "modes": results,
    }, indent=2))


if __name__ == "__main__":
    main()
