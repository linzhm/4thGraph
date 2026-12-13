"""Replay two real BW6-761 statements through an approved project contract v1 package."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
from time import perf_counter_ns

from acceptance import accept_funded_regtest
from build import RESIDUE_PROFILE, canonical, digest
from fourthgraph.benchmark.validation import ACTIVATION_HEIGHT, CONTEXT_PIN, Node, chain_metadata, stack_profile
from fourthgraph.bsv.script import push
from fourthgraph.workflow.project_contract import ProjectContract, checked_file
from prepare_residue import prepare, read_helper
from replay import DEFAULT_FIXTURES, chain_check, check, make_transactions, mutate_coordinate, read_json


def elapsed_ms(start):
    return round((perf_counter_ns() - start) / 1_000_000, 3)


def run(bundle, approved_digest, fixtures, node=None, *, funded=False):
    chain = chain_metadata()
    check("chain-gang pin", chain["commit"], CONTEXT_PIN)
    bundle = bundle.resolve()
    host = ProjectContract(bundle / "manifest.json", approved_digest)
    manifest = host.package
    descriptor = read_json(checked_file(bundle, manifest["template"]))
    check("residue profile", descriptor["profile"], RESIDUE_PROFILE)
    check("public input order", descriptor["public_input_order"], ["signal_0"])
    check("manifest template identity", (manifest["profile"], manifest["template_version"], manifest["script_era"]),
          (descriptor["profile"], descriptor["template_id"], descriptor["script_era"]))
    check("verification key digest", manifest["vk_sha256"], digest(canonical(descriptor["verification_key"])))
    check("helper file", checked_file(bundle, manifest["residue_helper"]), bundle / "prepare-residue.script")
    helper = read_helper(bundle)
    proofs = {name: bytes.fromhex(raw) for name, raw in read_json(fixtures / "proofs.json").items()}
    for value in (9, 16):
        spec = read_json(fixtures / f"public-{value}.json")
        check(f"fixture {value}", (int(spec["public_input"], 16), spec["verification_key"]),
              (value, descriptor["verification_key"]))
    check("distinct fixture proofs", proofs["public-9"] != proofs["public-16"], True)

    wasm, transactions, residue_ms = {}, {}, {}

    def call(label, operation, fields, expected):
        reply = host.call(operation, fields)
        check(f"{label} {operation} ({reply.get('status')})", reply["status"], expected)
        wasm[label] = {"operation": operation, "status": expected}
        return reply

    def packet(name, value, proof):
        scalar = value.to_bytes(48, "little")
        start = perf_counter_ns()
        residue = prepare(helper, scalar, proof)
        residue_ms[name] = elapsed_ms(start)
        return scalar + proof + residue

    packets = {value: packet(str(value), value, proofs[f"public-{value}"]) for value in (9, 16)}
    packets["mismatch"] = packet("mismatch", 16, proofs["public-9"])
    packets["wrong_vk"] = packet("wrong_vk", 9, proofs["other-vk"])

    identity = f"{manifest['profile']}@{manifest['template_version']}"
    lock = host.build_script_pubkey(identity, {})
    check("approved lock digest", digest(lock), descriptor["script_sha256"])
    check("repeat construction", host.build_script_pubkey(identity, {}), lock)
    wasm["build_twice"] = {"operation": "build_script_pubkey", "status": "Built"}
    call("wrong_id", "build_script_pubkey", {"template": RESIDUE_PROFILE + "@" + "00" * 32, "params": {}}, "UnknownTemplate")
    call("supplied_scalar", "build_script_pubkey", {"template": identity, "params": {"signal_0": "00" * 48}}, "InvalidParameters")

    def spend_request(parent, draft, label):
        request = host.request(parent, draft, 0, "verify")
        check(f"{label} recognized output", host.recognize(parent, draft.inputs[0].vout)["status"], "Match")
        wasm[f"{label}_recognize"] = {"operation": "recognize", "status": "Match"}
        request["prepared"] = host.prepare(parent, draft, 0, "verify")
        wasm[f"{label}_prepare"] = {"operation": "prepare_spend", "status": "Prepared"}
        return request

    def assemble(label, request, data):
        reply = call(label, "build_script_sig", {**request, "authorizations": [data.hex()]}, "Built")
        unlock = bytes.fromhex(reply["script_sig"])
        check(f"{label} canonical push", unlock, push(data))
        return unlock

    def verify(label, parent, tx, expected):
        start = perf_counter_ns()
        error = chain_check(parent, tx)
        row = {"chain_gang": error is None, "chain_gang_ms": elapsed_ms(start), "parent_txid": parent.txid(),
               "spend_txid": tx.txid(), "output_lock_bytes": len(lock), "unlock_bytes": len(tx.inputs[0].script),
               "parent_and_spend_bytes": len(parent.serialize()) + len(tx.serialize())}
        check(f"{label} chain-gang ({error})", row["chain_gang"], expected)
        if node:
            start = perf_counter_ns()
            row["bsv_node_verifyscript"], = node.verdicts(tx, [parent], timeout_us=8_000_000)
            row["bsv_node_verifyscript_ms"] = elapsed_ms(start)
            check(f"{label} BSV Node", row["bsv_node_verifyscript"], expected)
        if expected:
            row["stack"] = stack_profile(lock, tx.inputs[0].script)
        transactions[label] = row

    drafts = {}
    for value in (9, 16):
        parent, draft = make_transactions(lock, b"", bytes.fromhex(digest(f"v1:{value}".encode())))
        label = f"public_{value}"
        req = spend_request(parent, draft, label)
        unlock = assemble(label, req, packets[value])
        verify(label, parent, draft.with_script(0, unlock), True)
        drafts[value] = parent, draft, req
    check("distinct previous transactions", drafts[9][0].txid() != drafts[16][0].txid(), True)
    check("distinct witness bytes", packets[9] != packets[16], True)

    parent, draft, req = drafts[9]
    positive = packets[9]
    auth = {**req, "authorizations": [positive.hex()]}
    changed = replace(draft, locktime=draft.locktime + 1)
    changed_wire = host.request(parent, changed, 0, "verify")["transaction"]
    call("stale_candidate", "build_script_sig", {**auth, "transaction": changed_wire}, "CandidateMismatch")
    call("stale_amount", "build_script_sig", {**auth, "prevout": {**req["prevout"], "amount": 0}}, "CandidateMismatch")
    call("wrong_outpoint", "prepare_spend", {**req, "prevout": {**req["prevout"], "outpoint": "00" * 36}}, "CandidateMismatch")
    call("wrong_lock", "recognize", {"prevout": {**req["prevout"], "lock": (lock + b"\x61").hex()}}, "NoMatch")
    call("missing_amount", "recognize", {"prevout": {**req["prevout"], "amount": None}}, "MissingContext")
    call("wrong_path", "prepare_spend", {**req, "path": "sign"}, "UnsupportedPath")
    call("absent_authorization", "build_script_sig", {**auth, "authorizations": []}, "InvalidWitnessEncoding")
    call("extra_authorization", "build_script_sig", {**auth, "authorizations": [positive.hex()] * 2}, "InvalidWitnessEncoding")
    for name, malformed in {
        "truncated_packet": positive[:-1], "extra_scalar": positive + bytes(48),
        "scalar_at_modulus": int(descriptor["scalar_field_modulus"], 16).to_bytes(48, "little") + positive[48:],
        "proof_limb_at_modulus": positive[:48] + helper[1].to_bytes(96, "little") + positive[144:],
        "zero_residue": positive[:-576] + bytes(576),
    }.items():
        call(name, "build_script_sig", {**auth, "authorizations": [malformed.hex()]}, "InvalidWitnessEncoding")
    residue = positive[-576:]
    changed_limb = (int.from_bytes(residue[:96], "little") + 1) % helper[1]
    for name, data in {
        "wrong_statement": packets["mismatch"], "wrong_vk": packets["wrong_vk"],
        "changed_residue": positive[:-576] + mutate_coordinate(residue, 0, changed_limb),
    }.items():
        verify(name, parent, draft.with_script(0, assemble(name, req, data)), False)

    # The API prevents stale preparation; a fresh candidate can carry the same valid statement.
    req_changed = spend_request(parent, changed, "fresh_candidate")
    verify("fresh_candidate", parent, changed.with_script(0, assemble("fresh_candidate", req_changed, positive)), True)

    admission = None
    if funded:
        admission = accept_funded_regtest(node, lock, lambda p, d, name: assemble(
            f"funded_{name}", spend_request(p, d, f"funded_{name}"), packets[name]))
    return {
        "manifest_sha256": approved_digest, "template_id": manifest["template_version"],
        "vk_sha256": manifest["vk_sha256"], "script_era": manifest["script_era"],
        "module_sha256": manifest["module"]["sha256"], "input_order": descriptor["public_input_order"],
        "proof_bytes": 576, "residue_bytes": 576, "residue_generation_ms": residue_ms,
        "chain_gang": chain, "bsv_node_verifyscript_version": node.version if node else None,
        "wasm": wasm, "script_replay": transactions, "funded_regtest": admission,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--approved-manifest-sha256", required=True)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument("--funded", action="store_true", help="also admit and mine two spends in isolated regtest")
    args = parser.parse_args()
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if "REGTEST_COOKIE" in os.environ else None
    if args.funded:
        if node is None or os.environ.get("SCRIPT_LAB_REGTEST_PROFILE") != "long-script":
            parser.error("--funded requires tools/verify_node.sh --profile long-script")
        check("empty, peerless Chronicle regtest", (node.call("getblockcount", []), node.call("getconnectioncount", []),
              int(os.environ["SCRIPT_LAB_CHRONICLE_HEIGHT"])), (0, 0, ACTIVATION_HEIGHT))
    print(json.dumps(run(args.bundle, args.approved_manifest_sha256, args.fixtures, node, funded=args.funded),
                     indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
