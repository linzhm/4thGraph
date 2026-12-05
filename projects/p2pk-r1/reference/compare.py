"""Fund and spend P2PK-R1 and P2PKH-R1 controls using one regtest fixture."""

import argparse
from dataclasses import replace
from functools import cache
from hashlib import sha256
import json
import os
from pathlib import Path

from compile_p2pk_r1 import CANDIDATES, compile_lock
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import push
from msm_experiment import frozen_build
from payment import unlock
from replay_r1 import (CONTEXT_PIN, FIXTURE, FIXTURE_PATH, FLAG, FUNDING_COIN, MODES,
                       Input, Node, Output, Replay, Transaction, UTXO, chain_metadata, spend)
from test_payment import fixture_signature, signer

BASELINE = "p2pkh-r1-v0.8.0"
ARCHIVED = Path(__file__).resolve().parents[1] / "versions" / "v0.1.0"
PEER = {
    "lock_bytes": 29584, "article_lock_bytes": 29583, "spend_bytes": 231, "unlock_bytes": 170,
    "inputs": 1, "outputs": 1, "output_script_hex": "51",
    "funding_txid": "51c53430fe63108a2a1ddd231253df069fb424cc6f1bb0ee60b4b07792d3579a",
    "spend_txid": "476611a431172df767a73349522536fa78d63a83b560efbb695b853bf60b4b80",
    "article": "https://x.com/i/article/2093133411955384320",
    "chain": "BSV testnet",
}


@cache
def compiled(public_key, construction):
    return compile_lock(public_key, construction)


def signed(tx, index, amount, mode, key, patterns=()):
    return unlock(tx, index, amount, mode, lambda digest: fixture_signature(key, digest), patterns)


def record(runner, bootstrap, slot, name, owners, recipients, mode, *, controls=False):
    root = UTXO(bootstrap, slot)
    baseline = name == BASELINE
    if baseline:
        (template, pattern), _ = frozen_build("v0.8.0")
        before = [template.lock(owner) for _, _, owner in owners]
        after = [template.lock(owner) for _, _, owner in recipients]
        constructors = (pattern,)
    else:
        inputs = [compiled(public, name) for _, public, _ in owners]
        outputs = [compiled(public, name) for _, public, _ in recipients]
        before = [build.script for build in inputs]
        after = [build.script for build in outputs]
        constructors = tuple(build.pattern for build in outputs)
    locks = after if recipients else [b"\x51"]
    deposits = tuple(Output(FIXTURE["funding_satoshis_per_output"], lock) for lock in before)
    funding = Transaction((Input(root.outpoint.txid, root.outpoint.vout),), deposits,
                          version=FIXTURE["transaction_version"])
    funding = FUNDING_COIN.unlock(funding, 0, bootstrap, FLAG, None)
    funded = runner.record(funding, (root,))
    parents = tuple(UTXO(funding, index) for index in range(len(owners)))
    if baseline:
        payment = spend(funding, locks, constructors[0], owners, mode)
    else:
        payment = Transaction(tuple(Input(funding.txid_wire(), index) for index in range(len(owners))),
                              tuple(Output(FIXTURE["payment_satoshis_per_output"], raw) for raw in locks),
                              version=FIXTURE["transaction_version"])
        for index, (key, _, _) in enumerate(owners):
            payment = signed(payment, index, deposits[index].value, mode, key, constructors)
    negatives = {"changed_locktime": replace(payment, locktime=1)}
    if controls:
        wrong_key = signer(43)[0]  # Test-only key.
        negatives["different_owner"] = signed(payment, 0, deposits[0].value, mode, wrong_key, constructors)
        main, alt = evaluate(payment.inputs[0].script)
        if len(main) != 4 or alt:
            raise ValueError("expected preimage, signature, inverse and selector")
        for label, values in {
            "incorrect_inverse": (main[0], main[1], bytes(32), main[3]),
            "extra_public_key": (main[0], owners[0][1], *main[1:]),
        }.items():
            negatives[label] = payment.with_script(0, b"".join(map(push, values)))
    for invalid in negatives.values():
        runner.record(invalid, parents, expected=False)
    verified = runner.record(payment, parents)
    if not (funded["bsv_node"]["mined"] and verified["bsv_node"]["mined"]
            and verified["chain_gang"]["transaction"]):
        raise ValueError("both engines must accept the funded payment")
    return {
        "funding_txid": funded["txid"], "payment_txid": verified["txid"],
        "funding_bytes": funded["bytes"], "spend_bytes": verified["bytes"],
        "lock_bytes": list(map(len, before)), "successor_lock_bytes": list(map(len, locks)),
        "unlock_bytes": [len(item.script) for item in payment.inputs],
        "peak_stack_payload_bytes": verified["stack"]["combined_payload_bytes"],
        "constructor_bytes": [len(pattern.program) for pattern in constructors] if recipients else [],
        "rejected_by_both_engines": list(negatives),
    }


def compare():
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError("use the pinned Chronicle-aware chain-gang")
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
    if node.call("getblockcount", []) or node.call("getconnectioncount", []):
        raise ValueError("use fresh peerless regtest")
    runner = Replay(node, 3, "chronicle-v2", int(os.environ["SCRIPT_LAB_CHRONICLE_HEIGHT"]))
    owners = tuple(map(signer, FIXTURE["test_owner_scalars"]))
    recipients = tuple(map(signer, FIXTURE["test_recipient_scalars"]))
    public = owners[0][1]
    candidates = [compiled(public, name).metadata() for name in CANDIDATES]
    selected = min(candidates, key=lambda row: (row["lock_bytes"], row["otda_constructor_bytes"]))["construction"]
    if selected == "fixed-q-window":
        raise ValueError("expected a shorter fixed-base lowering")
    scenarios = {
        name: [(label, owners, recipients, mode) for label, mode in MODES.items()]
        for name in (BASELINE, "fixed-q-window", selected)
    }
    for name in scenarios:
        scenarios[name].append(("bip143-all-1x1-op-true", owners[:1], (), 0x41))
    # Also exercise the unpaired companion path on a real two-input spend.
    scenarios[selected].append(("otda-single-unpaired", owners, recipients[:1], 0x63))
    bootstrap = runner.fund(sum(map(len, scenarios.values())))
    rows = {}
    for name, cases in scenarios.items():
        rows[name] = {}
        for label, inputs, outputs, mode in cases:
            slot = sum(map(len, rows.values()))
            row = record(runner, bootstrap, slot, name, inputs, outputs, mode,
                         controls=(label == "bip143-all-1x1-op-true" and name != BASELINE))
            rows[name][label] = row
    return {"release": "0.1.0", "selected": selected, "fixture_sha256": sha256(FIXTURE_PATH.read_bytes()).hexdigest(),
            "engines": {"bsv_node_version": node.version, "chain_gang": engine},
            "local_builds": candidates, "funded_replay": rows, "brendan_lee_testnet": PEER}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check-release", action="store_true")
    args = parser.parse_args()
    report = compare()
    if args.check_release:
        archived = json.loads((ARCHIVED / "measurements.json").read_bytes())
        for field in ("selected", "fixture_sha256", "local_builds"):
            if report[field] != archived[field]:
                raise ValueError(f"replayed {field} differs from the archive")
        if report["funded_replay"].keys() != archived["funded_replay"].keys():
            raise ValueError("replayed constructions differ from the archive")
        for name, scenarios in report["funded_replay"].items():
            if scenarios.keys() != archived["funded_replay"][name].keys():
                raise ValueError(f"replayed scenarios differ for {name}")
            for label, row in scenarios.items():
                for field in ("lock_bytes", "spend_bytes", "unlock_bytes", "constructor_bytes",
                              "rejected_by_both_engines"):
                    if row[field] != archived["funded_replay"][name][label][field]:
                        raise ValueError(f"replayed {field} differs for {name} / {label}")
        selected = next(row for row in report["local_builds"] if row["construction"] == report["selected"])
        build = compiled(bytes.fromhex(selected["public_key_hex"]), report["selected"])
        for name, actual in (("lock.hex", build.script), ("otda-constructor.hex", build.pattern.program)):
            if bytes.fromhex((ARCHIVED / name).read_text()) != actual:
                raise ValueError(f"rebuilt artifact differs from {name}")
        from sample_payment import SAMPLE, verify

        node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
        _, _, report["payment_sample"] = verify(node, json.loads(SAMPLE.read_bytes()), build.script)
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
