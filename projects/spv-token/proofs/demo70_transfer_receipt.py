"""Use the existing #215/#226 handoff for the two locally pinned test credentials."""

import json
from pathlib import Path

from build_demo70_statement import REFERENCE, checksum
from demo70_context import public_signals, read
from demo70_transfer_context import authorize_roles, output_for, parse_transaction, prevouts, transfer_policy
from fourthgraph.bsv.transaction import Outpoint
from lifecycle_profile import require, selected_opening
from run import cli_report, load_evidence_adapter
from snarkjs_adapter import load_artifacts
from verifier import verify_host
from wallet_fixture import report_dict


def parse_outpoint(value):
    txid, vout = value.split(":")
    point = Outpoint(bytes.fromhex(txid)[::-1], int(vout))
    require(len(point.txid) == 32 and 0 <= point.vout < 2**32 and point.text() == value, "invalid exact outpoint")
    return point


def make_receipt(tx, point, policy, proof):
    return {
        "profile_id": policy["profile_id"],
        "parents": [[i, item.text()] for i, item in enumerate(prevouts(tx))],
        "output": point.text(), "opening_hex": selected_opening(tx, point.vout).hex(),
        "proof_hex": proof.read_bytes().hex(),
    }


def authorize_native(toolchain, receipt_dir, name, request_path):
    request = read(request_path)
    tx = parse_transaction(request["transaction_hex"])
    result = cli_report(toolchain, receipt_dir, name, "validate-spend", request_path)
    require(result["status"] == "accepted" and result["txid"] == tx.txid(), "native Script rejected the actual payment")
    parents = {parent.txid_wire(): parent for parent in map(parse_transaction, request["parents"])}
    require(set(parents) == {item.txid for item in tx.inputs} and len(parents) == len(request["parents"]),
            "native replay must contain just the actual direct parents")
    return tx, tuple(parents[item.txid] for item in tx.inputs)


def handoff(adapter, policy, name, tx, point, key_config, packet):
    vk = Path(key_config["path"])
    key_hash = key_config["sha256"]
    require(checksum(vk) == key_hash, "verification key differs from the locally approved test pin")
    require(tx.txid_wire() == point.txid and point.vout < len(tx.outputs), "local receive selection is absent")
    selected = tx.outputs[point.vout]
    public = public_signals(policy["policy_sha256"], policy["domain"], tx, point.vout)
    bindings = tuple(enumerate(prevouts(tx)))
    opening = selected_opening(tx, point.vout)

    def verify(claim, proof, actual_opening):
        if (claim.output != point or claim.parents != bindings or claim.actual_output != selected
                or actual_opening != opening):
            return False
        key, signals, parsed_proof = load_artifacts(read(vk), json.loads(proof), public)
        return verify_host(key, signals, parsed_proof)

    local = adapter.RecipientPolicy(
        policy["profile_id"], checksum(REFERENCE / "verifier.py"), key_hash,
        tuple(i for i, _ in bindings), point, 4096, 68, "proof", verify,
    )
    receipt = None
    if packet is not None:
        receipt = adapter.Receipt(
            packet["profile_id"], tuple((i, parse_outpoint(parent)) for i, parent in packet["parents"]),
            parse_outpoint(packet["output"]), bytes.fromhex(packet["proof_hex"]), bytes.fromhex(packet["opening_hex"]),
        )
    result = report_dict(adapter.verify_handoff(name, local, receipt, transaction=tx))
    result.update(public_inputs=public, local_key_approval="test_only")
    return result


def receive(toolchain, detached_toolchain, inbox, local, output):
    adapter = load_evidence_adapter(detached_toolchain, "detached_receipt")
    policy = transfer_policy()
    output.mkdir()
    tx, parents = authorize_native(toolchain, output, "transfer-script", inbox / "payment.request.json")
    authorize_roles(tx, parents, policy)
    expected = parse_outpoint(local["expected_r2_outpoint"])
    require(expected.vout == 0 and tx.outputs[0] == output_for(policy, "r2"), "expected the R2 output role")
    previous = parse_outpoint(local["expected_r1_prevout"])
    predecessor, _ = authorize_native(toolchain, output, "predecessor-script", inbox / "predecessor.request.json")
    require(prevouts(tx)[0] == previous and previous == Outpoint(predecessor.txid_wire(), 0)
            and predecessor.serialize() == parents[0].serialize()
            and predecessor.outputs[0] == output_for(policy, "r1"),
            "predecessor selected for R1 differs from the consumed token input")
    ordinary = handoff(adapter, policy, "r2-transfer", tx, expected, local["transfer_vk"],
                       read(inbox / "transfer.receipt.json"))
    source = inbox / "predecessor.receipt.json"
    prior = handoff(adapter, policy, "r2-predecessor", predecessor, previous, local["predecessor_vk"],
                    read(source) if source.is_file() else None)
    return {
        "scope": "offline_authorization_and_detached_test_proofs",
        "native_transfer": "accepted", "native_predecessor": "accepted",
        "actual_input_outpoints": [point.text() for point in prevouts(tx)],
        "ordinary_transfer": ordinary, "predecessor_credential": prior,
        "predecessor_credential_scope": "separate_fixed_fixture_statement",
        "test_receive_gate": "accepted" if ordinary["proof_status"] == prior["proof_status"] == "verified" else "blocked",
        "proof_enforcing_script": "unavailable_approved_package",
        "recursive_predecessor_verification_and_renewal": "not_run",
        "chain_inclusion_and_unspent_status": "not_run",
    }
