"""Prepare the single-right Demo-70 issuance fixture from approved policy and node receipts."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from managed_issuance import DeploymentPrepared
from proof_lineage import parse_outpoint
from shared.transaction import Transaction
from testnet_rpc import verify_probe


def read(path):
    return json.loads(path.read_bytes())


def prepare(deployment, node, output):
    policy = deployment["policy"]
    report = read(node / "summary.json")
    if report["scope"] != "isolated-regtest-node-admission" or policy["profile"]["approval"] != "test-only":
        raise ValueError("expected the isolated node replay and an approved test deployment")
    spends = []
    for stage, operation in (("genesis-right", "issuance-rights"), ("authorized-mint", "issuer-mint")):
        recorded = deployment["operations"][operation]
        mined = report["issuance_receipts"][stage]
        packet = read(node / stage / "inclusion.receipt.json")
        included = verify_probe(packet, bytes.fromhex(packet["header"]), mined["height"])
        if included != mined or packet["raw"] != recorded["signed_transaction"]:
            raise ValueError(f"{stage} differs from the selected node receipt or approved signed bytes")
        tx = Transaction.parse(bytes.fromhex(packet["raw"]))
        draft = DeploymentPrepared.build(policy, "issue", recorded["intent"]).transaction
        if tx.with_script(0, b"") != draft:
            raise ValueError(f"{stage} differs from the approved native issuance transaction")
        spends.append(tx)

    right, mint = spends
    anchor_txid, anchor_index = parse_outpoint(policy["anchor"])
    config = {"schema": "spv-token.managed-issuance-proof/1", "profile_sha256": policy["profile_sha256"],
              "anchor_wire": (anchor_txid + anchor_index.to_bytes(4, "little")).hex(),
              "right_output": right.outputs[0].serialize().hex(), "mint_output": mint.outputs[0].serialize().hex(),
              "right_unlocking_bytes": len(right.inputs[0].script), "mint_unlocking_bytes": len(mint.inputs[0].script)}
    values = {"policy.json": config,
              "witness.json": {"right_unlocking": right.inputs[0].script.hex(), "mint_unlocking": mint.inputs[0].script.hex()},
              "expect.json": {"outpoint": f"{mint.txid()}:0", "output_sha256": sha256(mint.outputs[0].serialize()).hexdigest()},
              "evidence.json": report["issuance_receipts"]}
    output.mkdir()
    for name, value in values.items():
        (output / name).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("deployment", "node-replay", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    try:
        prepare(read(args.deployment), args.node_replay, args.output)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"issuance fixture: {error}\n")
