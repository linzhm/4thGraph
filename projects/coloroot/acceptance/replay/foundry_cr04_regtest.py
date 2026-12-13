"""Fund and mine the CR04 Foundry lifecycle on a peerless BSV Node."""

import argparse
from hashlib import new, sha256
import json
import lzma
import os
from pathlib import Path

from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.script import push
from projects.coloroot.protocol.spend import UTXO, build_spend, signing_request
from fourthgraph.bsv.transaction import Outpoint, Output
from fourthgraph.replay.workflow import TestKeys
from projects.coloroot.protocol.token import BATCH_SLOTS, SIGHASH

from foundry_cr04_lifecycle import STAGES, load_build, replay_lifecycle
from foundry_management_case import RULE
from prover import ProofTools, setup
from regtest import RegtestDemo


FEE_SATS = 1_250_000


def _write(path, value):
    with path.open("x", encoding="utf-8") as destination:
        json.dump(value, destination, indent=2, sort_keys=True)
        destination.write("\n")


def mine_lifecycle(root, node, build):
    demo = RegtestDemo(node)
    keys = TestKeys()

    def ordinary(name, sats):
        return Output(sats, p2pkh_lock(new("ripemd160", sha256(keys.public[name]).digest()).digest()))

    funding = {}
    first, funding["anchor-and-sponsors"] = demo.fund((ordinary("alice", 10_000),) + (ordinary("operator", 2_000_000),) * 3)
    rest, funding["additional-sponsors"] = demo.fund((ordinary("operator", 2_000_000),) * 4)
    preparation, funding["verifier-fee"] = demo.fund((ordinary("settle", 3_000_000),))
    coins = (UTXO(preparation, 0),)
    batch = build_spend(coins, (Output(0, build.verifier_lock),) * BATCH_SLOTS)
    signer = signing_request("cr04-verifier-preparation", batch, 0, coins[0], "settle", keys.public["settle"],
                             SIGHASH, coins[0].output.script)
    batch = batch.with_script(0, push(keys.sign(signer) + bytes((SIGHASH,))) + push(signer.public_key))
    funding["verifier-batch"] = demo.mine(batch)
    _write(root / "funding.json", funding)
    sponsors = dict(zip(STAGES, (UTXO(first, 1), UTXO(first, 2), UTXO(first, 3),
                                *(UTXO(rest, index) for index in range(4))), strict=True))

    inclusions = {}
    inclusion_dir = root / "inclusion"
    inclusion_dir.mkdir()

    def submit(label, tx, previous):
        if demo.parents(tx) != tuple(previous):
            raise ValueError(f"{label}: replay parents differ from active regtest parents")
        admission = demo.mine(tx, require_block=False)
        _write(inclusion_dir / (label + ".json"), admission)
        if not admission["mined"]:
            raise ValueError(f"{label}: {admission.get('rpc_message', 'transaction did not enter a block')}")
        inclusions[label] = admission["inclusion"]
        print(f"{label} {tx.txid()} mined at height {admission['height']}", flush=True)

    result = replay_lifecycle(build, anchor=UTXO(first, 0), batch=batch, sponsors=sponsors, node=node,
                              submit=submit, fee_sats=FEE_SATS)
    chain = node.call("getblockchaininfo", [])
    tip = {"height": chain["blocks"], "block_hash": chain["bestblockhash"]}
    headers = {height: node.call("getblockhash", [height])
               for height in range(min(row["height"] for row in inclusions.values()), tip["height"] + 1)}
    if headers[tip["height"]] != tip["block_hash"] or set(inclusions) != set(STAGES):
        raise ValueError("regtest did not retain the complete lifecycle under one tip")
    spend = {stage: [demo.observe(Outpoint(tx.txid_wire(), index)) for index in range(2 if stage == "split" else 1)]
             for stage, tx in result.transactions.items()}
    active_tip = {"height": tip["height"], "hash": tip["block_hash"]}
    if any(row["tip"] != active_tip or row["status"] != ("unspent" if stage == "unfreeze" else "spent")
           for stage, rows in spend.items() for row in rows):
        raise ValueError("regtest spend observations differ from the mined transaction graph")
    _write(root / "regtest-view.json", {"network": "regtest", "tip": tip, "active_header_hashes": headers})
    policy = result.policy
    profile = {"issuance_anchor": policy.anchor.text(), "rule_sha256": policy.rule_id.hex(),
               "manager_key": policy.manager_key.hex(), "verifier_funding_txid": batch.txid(),
               "verifier_lock_field_sha256": policy.proof_lock_hash.hex()}
    _write(root / "lifecycle.json", {"scope": "isolated-regtest", "stages": {stage: tx.txid()
          for stage, tx in result.transactions.items()}, "profile": profile,
          "inclusion": inclusions, "spend": spend, "script_replay": result.report})
    with lzma.open(root / "transactions.json.xz", "xt", encoding="utf-8") as destination:
        json.dump(result.raw, destination, sort_keys=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--proof-tools", required=True, type=Path)
    parser.add_argument("--setup", type=Path, help="reuse a locally approved test-only Groth16 setup")
    parser.add_argument("--approved-setup-sha256")
    args = parser.parse_args()
    if (args.setup is None) != (args.approved_setup_sha256 is None):
        parser.error("use --setup and --approved-setup-sha256 together")
    tools = ProofTools(**{name: Path(value).resolve() for name, value in json.loads(args.proof_tools.read_bytes()).items()})
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if args.setup is None:
        build = setup(output=output / "proof", tools=tools, public_key=TestKeys().public["settle"], policy_digest=RULE,
                      companion_sats=0)
    else:
        if sha256((args.setup / "build.json").read_bytes()).hexdigest() != args.approved_setup_sha256:
            parser.error("saved setup differs from its locally approved manifest")
        build = load_build(args.setup, tools)
    mine_lifecycle(output, Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]), build)


if __name__ == "__main__":
    main()
