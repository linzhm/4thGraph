"""Prove and cold-verify CR04 receipts against a separately pinned regtest view."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
import lzma
from pathlib import Path

from fourthgraph.bsv.transaction import Outpoint, Transaction
from fourthgraph.replay.workflow import TestKeys
from projects.coloroot.protocol.managed import ManagedSettlementPolicy
from projects.coloroot.protocol.profile import parse_outpoint
from shared.token_foundry import AcceptedOutput, ReuseVerifiedReceipt

from foundry_cr04_lifecycle import STAGES
from lineage import encode_witness, receipt_claim, select_witness_transactions
from lineage_foundry import ManagedReceiptExpectation, encode_receipt_packet, receipt_adapter, receipt_pin
from lineage_renewal import BASE, RECURSIVE, ParentReceipt, ParentReceiptClaim, prove_renewed_receipt
from lineage_risc0 import GuestImage, Risc0Toolchain, Risc0Verifier, prove_receipt


INTENT = {
    "issue": (("alice", 10_000, False),),
    "split": (("bob", 4_000, False), ("review", 6_000, False)),
    "left": (("alice", 4_000, False),),
    "right": (("bob", 6_000, False),),
    "merge": (("alice", 10_000, False),),
    "freeze": (("alice", 10_000, True),),
    "unfreeze": (("alice", 10_000, False),),
}


def _write(path, value):
    with path.open("x", encoding="utf-8") as destination:
        json.dump(value, destination, sort_keys=True, indent=2)
        destination.write("\n")


def check_receipts(args):
    root = args.regtest
    run = json.loads((root / "lifecycle.json").read_bytes())
    raw_view = (root / "regtest-view.json").read_bytes()
    if sha256(raw_view).hexdigest() != args.approved_view_sha256:
        raise ValueError("regtest view differs from the receiver's local approval")
    view = json.loads(raw_view)
    if run["scope"] != "isolated-regtest" or view["network"] != "regtest":
        raise ValueError("expected an isolated CR04 regtest lifecycle")
    profile = run["profile"]
    policy = ManagedSettlementPolicy(parse_outpoint(profile["issuance_anchor"]), bytes.fromhex(profile["rule_sha256"]),
                                     bytes.fromhex(profile["verifier_funding_txid"])[::-1],
                                     bytes.fromhex(profile["manager_key"]), bytes.fromhex(profile["verifier_lock_field_sha256"]))
    with lzma.open(root / "transactions.json.xz", "rt", encoding="utf-8") as graph:
        transactions = {}
        for txid, data in json.load(graph).items():
            parsed = Transaction.parse(bytes.fromhex(data))
            if parsed.txid() != txid:
                raise ValueError("raw transaction archive contains an incorrect transaction ID")
            transactions[parsed.txid_wire()] = parsed
    keys = TestKeys()
    subset = STAGES[STAGES.index(args.checkpoint):]
    expectations = {
        f"{run['stages'][stage]}:{vout}": ManagedReceiptExpectation(sats, keys.public[name], frozen)
        for stage in subset for vout, (name, sats, frozen) in enumerate(INTENT[stage])
    }
    tools = Risc0Toolchain(**{key: Path(value) for key, value in json.loads(args.toolchain.read_bytes()).items()})
    verifier = Risc0Verifier(tools.checkpoint_verify)
    base_id = bytes.fromhex(args.approved_base_id)
    renewal_id = bytes.fromhex(args.approved_renewal_id)
    pin = receipt_pin(policy, verifier, base_image_id=base_id, renewal_image_id=renewal_id)
    if pin.artifact_sha256 != args.approved_verifier_sha256:
        raise ValueError("checkpoint verifier differs from the approved binary")
    headers = {int(height): item for height, item in view["active_header_hashes"].items()}
    tip = view["tip"]
    directory = args.output
    directory.mkdir(parents=True, exist_ok=True)
    available, reports, packets = {}, {}, {}

    def wallet(*, lookup=None):
        return receipt_adapter(policy, approved=pin, verifier=verifier, base_image_id=base_id, renewal_image_id=renewal_id,
                               headers=headers, trusted_tip_height=tip["height"], trusted_tip_hash=tip["block_hash"],
                               expectations=expectations, lookup_receipt=lookup)

    image = GuestImage(args.base_image, base_id)
    for stage in subset:
        tx = transactions[bytes.fromhex(run["stages"][stage])[::-1]]
        for vout in range(len(INTENT[stage])):
            label = f"{stage}-{vout}"
            point = Outpoint(tx.txid_wire(), vout)
            output = tx.outputs[vout]
            path = directory / f"{label}.bin"
            base = stage == args.checkpoint
            if base and args.preproved_base is not None:
                path = args.preproved_base.resolve(strict=True)
                proving = {"reused_local_receipt": True}
            elif base:
                witness = encode_witness(policy=policy, target=point,
                                          transactions=select_witness_transactions(policy, point, transactions))
                proving = asdict(prove_receipt(tools, image, witness, path, base_id, receipt_claim(policy, point, output)))
            else:
                parents = tuple(available[Outpoint(item.txid, item.vout)] for item in tx.inputs[:-2])
                proving = prove_renewed_receipt(transaction=tx, target=point, parents=parents, policy=policy,
                                                renewal_image_id=renewal_id, base_image_id=base_id,
                                                renewal_host=args.renewal_host, r0vm=tools.r0vm, renewal_image=args.renewal_image,
                                                destination=path)
            packet = encode_receipt_packet(tx.serialize(), run["inclusion"][stage], path.read_bytes(), renewed=not base)
            exact = point.text()
            request = {"network": "regtest", "outpoint": exact, "packet": packet}
            cold = wallet().dispatch("receive", "validate", request)
            if cold.provenance != "proof" or cold.spend is not None:
                raise ValueError("cold receipt overstated or omitted independently verified evidence")
            accepted = AcceptedOutput(exact, sha256(output.serialize()).hexdigest(), pin.profile_sha256)
            planner = wallet(lookup=lambda current: (label, packet) if current == accepted else None)
            if planner.prepare_received_output(accepted) != ReuseVerifiedReceipt(accepted, label):
                raise ValueError("receipt was not eligible for same-output preparation before the next send")
            available[point] = ParentReceipt(ParentReceiptClaim(BASE if base else RECURSIVE, point, output), path)
            packets[label] = request
            reports[label] = {"receive": asdict(cold), "proof_bytes": path.stat().st_size, "proving": proving,
                              "receipt_plan": "reuse_verified_receipt", "receiver_ancestor_transactions": 0}
            _write(directory / f"{label}.report.json", reports[label])
            print(f"{label} {exact} proof verified with {cold.inclusion.confirmations} confirmations", flush=True)

    terminal = packets["unfreeze-0"]
    verified = wallet().dispatch("verify", "validate", terminal)
    if verified != wallet().dispatch("receive", "validate", terminal):
        raise ValueError("receive and verify disagree on the unfrozen successor")
    freeze = packets["freeze-0"]
    swapped = json.loads(terminal["packet"])
    swapped["proof"] = json.loads(freeze["packet"])["proof"]
    try:
        wallet().dispatch("verify", "validate", {**terminal, "packet": json.dumps(swapped).encode()})
    except RuntimeError as error:
        if "different checkpoint digest" not in str(error):
            raise
    else:
        raise ValueError("accepted the frozen predecessor's proof for the unfrozen output")
    return {"scope": "CR04 cold receipt acceptance", "checkpoint": args.checkpoint, "pin": asdict(pin),
            "base_image_id": base_id.hex(), "renewal_image_id": renewal_id.hex(), "trusted_tip": tip,
            "receipt_reports": reports, "wrong_outpoint_proof": "rejected",
            "proof_only_current_spend": "unknown", "tip_scoped_node_spend": run["spend"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("regtest", "output", "toolchain", "base_image", "renewal_host", "renewal_image"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path, required=True)
    for name in ("approved_view_sha256", "approved_base_id", "approved_renewal_id", "approved_verifier_sha256"):
        parser.add_argument("--" + name.replace("_", "-"), required=True)
    parser.add_argument("--checkpoint", choices=("issue", "merge"), default="merge")
    parser.add_argument("--preproved-base", type=Path)
    args = parser.parse_args()
    _write(args.output / "receipts.json", check_receipts(args))


if __name__ == "__main__":
    main()
