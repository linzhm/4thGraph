"""Start an actual receipt worker from a mined CR04 receive, then choose a new payment."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from hashlib import sha256
import json
import lzma
from pathlib import Path
import subprocess
from threading import Event
from time import monotonic_ns

from fourthgraph.bsv.transaction import Outpoint, Transaction
from fourthgraph.replay.workflow import TestKeys
from projects.coloroot.contract.foundry_management import management_adapter, management_pin
from projects.coloroot.protocol.managed import ManagedSettlementPolicy, open_managed_token
from projects.coloroot.protocol.profile import parse_outpoint
from shared.token_foundry import AcceptedOutput, PrepareReceipt, PROJECT_ABI

from lineage_foundry import IncomingReceiptMaterial, ManagedReceiptExpectation, encode_receipt_packet, receipt_adapter, receipt_pin
from lineage_inclusion import verify_lineage_inclusion
from lineage_renewal import BASE, ParentReceipt, ParentReceiptClaim, _renewal_material, _write_material
from lineage_risc0 import Risc0Toolchain, Risc0Verifier


def read(path):
    return json.loads(path.read_bytes())


def write(path, result):
    path.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def incoming(root, stage):
    row = read(root / "inclusion" / (stage + ".json"))
    return Transaction.parse(bytes.fromhex(row["raw"])), row["inclusion"]


def reproduce(args):
    archive = args.regtest
    run = read(archive / "lifecycle.json")
    view = archive / "regtest-view.json"
    if sha256(view.read_bytes()).hexdigest() != args.approved_view_sha256:
        raise ValueError("regtest chain view differs from the locally approved artifact")
    profile = run["profile"]
    policy = ManagedSettlementPolicy(
        parse_outpoint(profile["issuance_anchor"]), bytes.fromhex(profile["rule_sha256"]),
        bytes.fromhex(profile["verifier_funding_txid"])[::-1], bytes.fromhex(profile["manager_key"]),
        bytes.fromhex(profile["verifier_lock_field_sha256"]),
    )
    tools = Risc0Toolchain(**{key: Path(value) for key, value in read(args.toolchain).items()})
    verifier = Risc0Verifier(tools.checkpoint_verify)
    image_ids = {"base_image_id": bytes.fromhex(args.approved_base_id),
                 "renewal_image_id": bytes.fromhex(args.approved_renewal_id)}
    pin = receipt_pin(policy, verifier, **image_ids)
    if pin.artifact_sha256 != args.approved_verifier_sha256:
        raise ValueError("native receipt verifier differs from local approval")
    keys = TestKeys()

    issue, issue_opening = incoming(archive, "issue")
    previous = Outpoint(issue.txid_wire(), 0)
    received, opening = incoming(archive, "split")
    selected = Outpoint(received.txid_wire(), 1)
    with lzma.open(archive / "transactions.json.xz", "rt", encoding="utf-8") as source:
        transactions = json.load(source)
    input_heights = {}
    if args.before_inclusion:
        funding = (archive / "funding.json").read_bytes()
        if sha256(funding).hexdigest() != args.approved_funding_sha256:
            raise ValueError("funding heights differ from the locally approved archive")
        input_heights = {item["txid"]: item["height"] for item in json.loads(funding).values()}
        input_heights[issue.txid()] = issue_opening["height"]

    def input_parent(txid):
        key = txid[::-1].hex()
        if key in transactions and key in input_heights:
            return bytes.fromhex(transactions[key]), input_heights[key]
        return None

    issue_receipt = args.issue_receipt.resolve(strict=True)
    parent = ParentReceipt(ParentReceiptClaim(BASE, previous, issue.outputs[0]), issue_receipt)
    parent_packet = encode_receipt_packet(issue.serialize(), issue_opening, issue_receipt.read_bytes(), renewed=False)
    height = opening["height"]
    headers = {int(h): value for h, value in read(view)["active_header_hashes"].items()}
    acceptance_height = height - int(args.before_inclusion)
    inclusion_ref = None if args.before_inclusion else "receive:inclusion"
    local_material = IncomingReceiptMaterial("receive:wire", received.serialize(), inclusion_ref,
                                             None if args.before_inclusion else opening)
    issue_ref = "receive:issue-receipt"
    references = (local_material.transaction_ref, issue_ref)
    if inclusion_ref is not None:
        verify_lineage_inclusion(local_material.raw_tx, selected, opening, headers.get)
        references = (local_material.transaction_ref, inclusion_ref, issue_ref)
    received_token = open_managed_token(received.outputs[1], policy)
    if received_token is None or (received_token.sats, received_token.holder, received_token.frozen) != (
        6_000, keys.public["review"], False,
    ):
        raise ValueError("unexpected wallet receive under the approved policy")

    def adapter_at(tip_height):
        active = {block_height: digest for block_height, digest in headers.items() if block_height <= tip_height}
        return receipt_adapter(
            policy, approved=pin, verifier=verifier, **image_ids, headers=active, trusted_tip_height=tip_height,
            trusted_tip_hash=active[tip_height], expectations={
                selected.text(): ManagedReceiptExpectation(6_000, keys.public["review"], False),
                previous.text(): ManagedReceiptExpectation(10_000, keys.public["alice"], False),
            }, lookup_incoming=lambda output: local_material if output.outpoint == selected.text() else None,
            lookup_predecessor=lambda outpoint: (issue_ref, parent_packet) if outpoint == previous.text() else None,
            lookup_input_parent=input_parent, chronicle_activation_height=args.chronicle_activation_height,
        )

    acceptance = adapter_at(acceptance_height)
    accepted = AcceptedOutput(selected.text(), sha256(received.outputs[1].serialize()).hexdigest(), pin.profile_sha256)
    args.output.mkdir(parents=True, exist_ok=False)
    write(args.output / "accepted.json", asdict(accepted))
    accepted_ns = monotonic_ns()
    start = Event()
    events = {}
    proof = args.output / "pending-receipt.bin"

    def prepare(plan):
        if plan != PrepareReceipt(accepted, references):
            raise ValueError("worker received unexpected local receipt inputs")
        witness, journal, assumptions = _renewal_material(
            policy=policy, target=selected, transaction=received, parents=(parent,), **image_ids,
        )
        _write_material(args.output, witness, journal, assumptions)
        mode = "prove" if args.prove else "execute"
        target = proof if args.prove else "-"
        with subprocess.Popen(
            [args.renewal_host.resolve(strict=True), mode, tools.r0vm, args.renewal_image.resolve(strict=True),
             args.output / "witness.bin", args.output / "journal.bin", image_ids["renewal_image_id"].hex(),
             target, args.output / "assumptions.json"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as process:
            events["actual_receipt_job_started_ns"] = monotonic_ns()
            start.set()
            stdout, stderr = process.communicate()
            if process.returncode:
                raise RuntimeError(stderr.strip())
        result = json.loads(stdout)
        status = "proved_and_verified" if args.prove else "executed"
        if result.get("status") != status or result.get("journal") != journal.hex():
            raise ValueError("renewal host did not finish with the expected journal")
        return result

    with ThreadPoolExecutor(max_workers=1) as executor:
        plan = acceptance.prepare_received_output(accepted)
        if not isinstance(plan, PrepareReceipt) or plan.input_refs != references:
            raise ValueError("incoming output did not produce the expected detached receipt plan")
        future = executor.submit(prepare, plan)
        if not start.wait(timeout=10):
            if future.done():
                future.result()
            raise RuntimeError("receipt worker never started")
        # Only now choose the next draft's funding, destination and fee.
        right, _ = incoming(archive, "right")
        spender = management_adapter(policy, approved=management_pin(policy))
        spending_inputs = {
            "token_inputs": [{"transaction": received.serialize().hex(), "vout": selected.vout}],
            "sponsor": {"transaction": transactions[right.inputs[1].txid[::-1].hex()], "vout": right.inputs[1].vout},
            "companion": {"transaction": transactions[right.inputs[2].txid[::-1].hex()], "vout": right.inputs[2].vout},
            "sponsor_key": keys.public["operator"].hex(), "companion_key": keys.public["settle"].hex(),
        }
        first = spender.dispatch("transfer", "prepare", {
            **spending_inputs, "token_outputs": [{"holder_key": keys.public["operator"].hex(), "sats": 6_000}],
            "fee_sats": 1_250_000,
        })
        constructed_ns = monotonic_ns()
        revised = spender.dispatch("transfer", "prepare", {
            **spending_inputs, "token_outputs": [{"holder_key": keys.public["settle"].hex(), "sats": 6_000}],
            "fee_sats": 1_300_000,
        })
        if first["candidate"] == revised["candidate"] or not accepted_ns < events["actual_receipt_job_started_ns"] < constructed_ns:
            raise ValueError("receipt work did not precede construction of the next spend")
        result = {"outpoint": accepted.outpoint, "plan_refs": list(plan.input_refs), "foundry_project_abi": PROJECT_ABI,
                  "accepted_ns": accepted_ns, **events, "later_spend_constructed_ns": constructed_ns,
                  "acceptance_header_height": acceptance_height, "inclusion_height": height,
                  "current_inclusion_at_acceptance": inclusion_ref is not None,
                  "pending_input_validation": "chain-gang" if args.before_inclusion else None,
                  "later_spend_candidate": first["candidate"], "revised_spend_candidate": revised["candidate"]}
        write(args.output / "timeline.json", result)
        print("Actual receipt worker started before constructing the later CR04 payment", flush=True)
        result["receipt_worker"] = future.result()
    if args.prove:
        packet = encode_receipt_packet(received.serialize(), opening, proof.read_bytes(), renewed=True)
        verified = adapter_at(height).dispatch("verify", "validate", {
            "network": "regtest", "outpoint": selected.text(), "packet": packet,
        })
        result["receipt_worker"]["receipt"] = asdict(verified)
        proof.rename(args.output / "receipt.bin")
    write(args.output / "report.json", result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("regtest", "output", "toolchain", "issue_receipt", "renewal_host", "renewal_image"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path, required=True)
    for name in ("approved_view_sha256", "approved_base_id", "approved_renewal_id", "approved_verifier_sha256"):
        parser.add_argument("--" + name.replace("_", "-"), required=True)
    parser.add_argument("--before-inclusion", action="store_true", help="accept the wire before its block is known")
    parser.add_argument("--approved-funding-sha256", help="approval of funding.json and the parent creation heights")
    parser.add_argument("--chronicle-activation-height", type=int, help="the locally approved regtest activation height")
    parser.add_argument("--prove", action="store_true", help="publish a freshly proved and verified receipt")
    args = parser.parse_args()
    if args.before_inclusion and (args.approved_funding_sha256 is None or args.chronicle_activation_height is None):
        parser.error("--before-inclusion requires the local funding approval and Chronicle activation height")
    reproduce(args)


if __name__ == "__main__":
    main()
