"""Rebuild the BW6-761 releases and accept the current verifier on pinned engines."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from build import ABI, BASE_FINAL_POWER, BASE_LAYOUT, PROFILE, PROJECT, build, canonical, digest
from fourthgraph.benchmark.admission import submit_and_mine
from fourthgraph.benchmark.validation import (
    ACTIVATION_HEIGHT, CONTEXT_PIN, SPEND_HEIGHT, UTXO_HEIGHT, Node, chain_metadata,
)
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import FORKID, SIGHASH_ALL, Input, Output, Transaction
from prepare_residue import prepare, read_helper
from replay import DEFAULT_FIXTURES, check, make_transactions, read_json
from runtime_replay import replay
from test_runtime_chain_gang import RuntimeChainGangTests, scalar_bytes


def verify_artifacts(release, scratch):
    bundle = release / "contract"
    manifest = read_json(release / "manifest.json")
    descriptor = read_json(bundle / "descriptor.json")
    expected = read_json(release / "build.json")["artifacts"]
    names = {path.name for path in bundle.iterdir()}
    check("listed artifacts", names, set(expected))
    check("manifest artifacts", {f"contract/{name}" for name in names}, set(manifest["artifacts"]))
    for name, metadata in expected.items():
        raw = (bundle / name).read_bytes()
        check(f"artifact {release.name}/{name}", {"bytes": len(raw), "sha256": digest(raw)}, metadata)
    lock = (bundle / "template.script").read_bytes()
    check("ABI", descriptor["abi"], ABI)
    check("canonical descriptor", (bundle / "descriptor.json").read_bytes(), canonical(descriptor))
    semantics = {k: v for k, v in descriptor.items() if k not in {"template_id", "script_sha256", "script_bytes"}}
    template_id = descriptor["template_id"]
    check("template ID", digest(canonical(semantics)), template_id)
    check("template prefix", lock[:34], push(bytes.fromhex(template_id)) + b"\x75")
    check("lock descriptor", (digest(lock), len(lock)), (descriptor["script_sha256"], descriptor["script_bytes"]))
    check("lock core hash", digest(lock[34:]), descriptor["core_sha256"])

    rebuilt = scratch / release.name
    if descriptor["profile"] == PROFILE:
        spec = read_json(DEFAULT_FIXTURES / "public-9.json")
        options = {"layout": descriptor.get("arithmetic_layout", BASE_LAYOUT),
                   "final_power": descriptor.get("final_power", BASE_FINAL_POWER)}
    else:
        spec = read_json(release / "template-input.json")
        options = {}
    rebuilt_artifacts = build(spec, rebuilt, **options)["artifacts"]
    check("rebuilt artifact names", set(rebuilt_artifacts), names)
    # The SDK can change the reactor binary independently of the compiled Script.
    # A rebuilt reactor with a new digest must pass the same ABI and replay tests.
    for name in names - {"verifier.wasm"}:
        check(f"byte-identical rebuild {release.name}/{name}", (rebuilt / name).read_bytes(), (bundle / name).read_bytes())
    return descriptor, lock, expected, rebuilt_artifacts


def wasm_call(bundle, descriptor, module_hash, nodejs, op, status, **fields):
    request = {"profile": descriptor["profile"], "template_id": descriptor["template_id"], **fields}
    process = subprocess.run(
        [nodejs, "--no-warnings", str(PROJECT / "contract/invoke.mjs"), str(bundle / "verifier.wasm"), module_hash, op],
        input=canonical(request), check=True, capture_output=True,
    )
    result = json.loads(process.stdout)
    check(f"{bundle.parent.name}/{op}", result["status"], status)
    success_fields = {"Constructed": {"template_id", "lock"}, "Match": {"template_id"},
                      "Assembled": {"template_id", "unlock"}}
    if descriptor["profile"] == PROFILE:
        for keys in success_fields.values():
            keys.add("public_input")
    else:
        success_fields["Assembled"].add("public_input")
    check(f"{op} response fields", set(result) - {"status"}, success_fields.get(status, set()))
    if status in success_fields:
        check(f"{op} template ID", result["template_id"], descriptor["template_id"])
        if descriptor["profile"] == PROFILE:
            check(f"{op} fixed input", result["public_input"], descriptor["public_input"])
    return result


def assemble_witness(bundle, descriptor, module_hash, nodejs, lock, scalar, proof, residue):
    result = wasm_call(bundle, descriptor, module_hash, nodejs, "assemble_unlock", "Assembled",
                       lock=lock.hex(), public_input=scalar.hex(), proof=proof.hex(), residue=residue.hex())
    unlock = bytes.fromhex(result["unlock"])
    check("assembled public input", result["public_input"], scalar.hex())
    check("assembled witness bytes", unlock, push(scalar + proof + residue))
    return unlock


def script_verdict(tx, parents, expected, node, *, heights=None, spend_height=SPEND_HEIGHT):
    context = {"spend_height": spend_height, "activation_height": ACTIVATION_HEIGHT,
               "utxo_heights": heights or (UTXO_HEIGHT,) * len(tx.inputs)}
    # Supply each parent transaction once to chain-gang, even for two outputs from it.
    unique = {parent.txid(): parent for parent in parents}
    try:
        validate_at_heights(tx, list(unique.values()), **context)
        chain_accepted = True
    except ValueError as error:
        if not is_chain_gang_script_rejection(error):
            raise
        chain_accepted = False
    check(f"chain-gang {tx.txid()}", chain_accepted, all(expected))
    node_result = node.verdicts(tx, parents, timeout_us=8_000_000, **context) if node else None
    if node:
        check(f"BSV Node {tx.txid()}", node_result, expected)
    return {"txid": tx.txid(), "chain_gang": chain_accepted, "bsv_node_verifyscript": node_result}


def accept_legacy(bundle, descriptor, lock, artifacts, current_lock, nodejs, node, proofs):
    wasm = artifacts["verifier.wasm"]["sha256"]
    fixed = descriptor["profile"] == PROFILE
    public_input = descriptor["public_input"] if fixed else scalar_bytes(9).hex()
    construct_args = {"public_input": public_input} if fixed else {}
    result = wasm_call(bundle, descriptor, wasm, nodejs, "construct_lock", "Constructed", **construct_args)
    check("legacy constructed lock", bytes.fromhex(result["lock"]), lock)
    wasm_call(bundle, descriptor, wasm, nodejs, "recognize", "Match", lock=lock.hex())
    wasm_call(bundle, descriptor, wasm, nodejs, "recognize", "NoMatch", lock=current_lock.hex())
    cases = {}
    for name, ok in (("public-9", True), ("public-16", False)):
        proof = proofs[name]
        result = wasm_call(bundle, descriptor, wasm, nodejs, "assemble_unlock", "Assembled",
                           lock=lock.hex(), public_input=public_input, proof=proof.hex())
        unlock = bytes.fromhex(result["unlock"])
        check("legacy witness codec", unlock, push(proof if fixed else scalar_bytes(9) + proof))
        parent, tx = make_transactions(lock, unlock)
        cases[name] = script_verdict(tx, [parent], [ok], node)
    return cases


def accept_runtime_interfaces(bundle, descriptor, module_hash, lock, nodejs, node, scratch, proof, residue):
    fixture = read_json(bundle.parent / "fixtures/runtime-boundary-proofs.json")
    other = scratch / "independent-vk" / "contract"
    build(fixture["template_input"], other)
    other_descriptor = read_json(other / "descriptor.json")
    other_hash = digest((other / "verifier.wasm").read_bytes())
    other_id = other_descriptor["template_id"]
    check("independent VK profile", other_descriptor["profile"], descriptor["profile"])
    check("distinct template IDs", other_id != descriptor["template_id"], True)
    check("independent VK template ID", other_id, fixture["template_id"])
    result = wasm_call(other, other_descriptor, other_hash, nodejs, "construct_lock", "Constructed")
    other_lock = bytes.fromhex(result["lock"])
    check("independent lock bytes", other_lock, (other / "template.script").read_bytes())
    check("independent lock hash", digest(other_lock), fixture["script_sha256"])
    wasm_call(other, other_descriptor, other_hash, nodejs, "recognize", "Match", lock=other_lock.hex())
    wasm_call(other, other_descriptor, other_hash, nodejs, "recognize", "NoMatch", lock=lock.hex())

    scalar = scalar_bytes(9)
    payload = {"public_input": scalar.hex(), "proof": proof.hex(), "residue": residue.hex()}
    wasm_cases = {}
    for name, op, status, fields in (
        ("wrong_vk_id", "construct_lock", "NoMatch", {"template_id": other_id}),
        ("caller_supplied_lock", "construct_lock", "InvalidRequest", {"lock": lock.hex()}),
        ("proof_at_construction", "construct_lock", "InvalidRequest", {"proof": proof.hex()}),
        ("wrong_vk_lock", "recognize", "NoMatch", {"lock": other_lock.hex()}),
        ("wrong_id_for_exact_lock", "recognize", "NoMatch", {"lock": lock.hex(), "template_id": other_id}),
        ("noncanonical_lock_hex", "recognize", "NoMatch", {"lock": lock.hex().upper()}),
        ("witness_at_recognition", "recognize", "InvalidRequest", {"lock": lock.hex(), **payload}),
        ("wrong_vk_at_assembly", "assemble_unlock", "NoMatch", {"lock": other_lock.hex(), **payload}),
        ("wrong_profile_at_assembly", "assemble_unlock", "UnsupportedProfile",
         {"profile": PROFILE, "lock": lock.hex(), **payload}),
    ):
        result = wasm_call(bundle, descriptor, module_hash, nodejs, op, status, **fields)
        wasm_cases[name] = {"operation": op, "status": result["status"]}

    cases = {}
    p = int(descriptor["base_field_modulus"], 16)
    for name, field, malformed, status in (
        ("truncated_proof", "proof", proof[:-1], "InvalidProofEncoding"),
        ("extended_proof", "proof", proof + b"\x00", "InvalidProofEncoding"),
        ("last_proof_coordinate_equals_p", "proof", proof[:-96] + p.to_bytes(96, "little"), "InvalidProofEncoding"),
        ("last_residue_coordinate_equals_p", "residue", residue[:-96] + p.to_bytes(96, "little"), "InvalidResidueEncoding"),
    ):
        malformed_fields = {**payload, field: malformed.hex()}
        result = wasm_call(bundle, descriptor, module_hash, nodejs, "assemble_unlock", status,
                           lock=lock.hex(), **malformed_fields)
        wasm_cases[name] = {"operation": "assemble_unlock", "status": result["status"]}
        raw = b"".join(bytes.fromhex(malformed_fields[key]) for key in ("public_input", "proof", "residue"))
        parent, spend = make_transactions(lock, push(raw))
        cases[name] = script_verdict(spend, [parent], [False], node)

    helper = read_helper(other)
    for name, vector in fixture["statements"].items():
        scalar, proof = bytes.fromhex(vector["public_input"]), bytes.fromhex(vector["proof"])
        unlock = assemble_witness(other, other_descriptor, other_hash, nodejs, other_lock,
                                  scalar, proof, prepare(helper, scalar, proof))
        parent, spend = make_transactions(other_lock, unlock)
        cases[name] = script_verdict(spend, [parent], [True], node)
        parent, spend = make_transactions(lock, unlock)
        cases[f"{name}_at_wrong_vk"] = script_verdict(spend, [parent], [False], node)
    return {"independent_vk_template_id": other_id, "wasm_rejections": wasm_cases, "transactions": cases}


def accept_outpoints(lock, witnesses, node):
    parent = Transaction((Input(b"\x12" * 32, 0),), (Output(100_000, lock),) * 2)
    tx = Transaction(tuple(Input(parent.txid_wire(), slot, witnesses[value])
                           for slot, value in enumerate((9, 16))), (Output(190_000, b"\x51"),))
    results = {
        "both_valid": script_verdict(tx, [parent, parent], [True, True], node),
        "second_statement_mismatch": script_verdict(tx.with_script(1, witnesses["mismatch"]),
                                                     [parent, parent], [True, False], node),
    }
    first = tx.inputs[0]
    for name, bad_input, reason in (
        ("wrong_txid", replace(first, txid=b"\x34" * 32), "Unable to find hash"),
        ("wrong_vout", replace(first, vout=2), "Invalid Outpoint index"),
    ):
        invalid = replace(tx, inputs=(bad_input, tx.inputs[1]))
        try:
            validate_at_heights(invalid, [parent], spend_height=SPEND_HEIGHT, activation_height=ACTIVATION_HEIGHT,
                                utxo_heights=(UTXO_HEIGHT, UTXO_HEIGHT))
        except ValueError as error:
            if not str(error).startswith(f"A provided data is not valid `{reason}"):
                raise
            results[name] = {"txid": invalid.txid(), "chain_gang_context_error": str(error)}
        else:
            raise ValueError(f"chain-gang accepted {name}")
    return results


def accept_funded_regtest(node, lock, assemble):
    from fourthgraph.replay.workflow import Replay, SOURCE

    # Use the repository's known test wallet source. Its output and the detached node are regtest only.
    bootstrap = Replay(node, 0, "chronicle-v2", ACTIVATION_HEIGHT).fund(2)
    bootstrap_height = node.call("getblockcount", [])
    destination = Output(720_000, lock)
    results = {}
    for slot, value in enumerate((9, 16)):
        deployment = Transaction((Input(bootstrap.txid_wire(), slot),), (destination,))
        deployment = SOURCE.unlock(deployment, 0, bootstrap, FORKID | SIGHASH_ALL, None)
        height = node.call("getblockcount", []) + 1
        script_verdict(deployment, [bootstrap], [True], node, heights=(bootstrap_height,), spend_height=height)
        funded = submit_and_mine(node, deployment)
        check("funding mined", funded["mined"], True)
        previous = node.call("gettxout", [deployment.txid(), 0])
        check("actual output Script", previous["scriptPubKey"]["hex"], lock.hex())

        draft = Transaction((Input(deployment.txid_wire(), 0),),
                            (replace(SOURCE.output, value=710_000),))
        context = {"heights": (funded["height"],), "spend_height": node.call("getblockcount", []) + 1}
        outcome = {"deployment": funded}
        if value == 16:
            invalid = draft.with_script(0, assemble(deployment, draft, "mismatch"))
            script_verdict(invalid, [deployment], [False], node, **context)
            refused = submit_and_mine(node, invalid)
            check("wrong statement mempool rejection", (refused["mempool"], refused["rpc_code"]), (False, -26))
            check("mempool Script rejection", "mandatory-script-verify-flag-failed" in refused["rpc_message"], True)
            outcome["wrong_statement"] = refused
        tx = draft.with_script(0, assemble(deployment, draft, value))
        script_verdict(tx, [deployment], [True], node, **context)
        spend = submit_and_mine(node, tx)
        check("valid spend mined", spend["mined"], True)
        check("spent output absent", node.call("gettxout", [deployment.txid(), 0]), None)
        total = funded["bytes"] + spend["bytes"]
        check("funded path under 500,000 B", total < 500_000, True)
        results[str(value)] = {**outcome, "spend": spend, "path_bytes": total}
    return results


def accept(nodejs, node, scratch):
    versions = PROJECT / "versions"
    index = read_json(versions / "index.json")
    release = versions / f"v{index['current']}"
    bundle = release / "contract"
    lock = (bundle / "template.script").read_bytes()
    proofs = {name: bytes.fromhex(raw) for name, raw in read_json(DEFAULT_FIXTURES / "proofs.json").items()}
    releases = {}
    for version in index["versions"]:
        directory = versions / f"v{version}"
        descriptor, code, artifacts, rebuilt = verify_artifacts(directory, scratch)
        changed_wasm = rebuilt["verifier.wasm"] != artifacts["verifier.wasm"]
        row = {"template_id": descriptor["template_id"], "artifacts": artifacts,
               "rebuild": "script-artifacts-byte-identical" if changed_wasm else "byte-identical"}
        if changed_wasm:
            row["rebuilt_wasm"] = rebuilt["verifier.wasm"]
        if directory != release:
            row["compatibility"] = accept_legacy(directory / "contract", descriptor, code, artifacts, lock, nodejs, node, proofs)
            if changed_wasm:
                row["rebuilt_compatibility"] = accept_legacy(scratch / directory.name, descriptor, code, rebuilt,
                                                              lock, nodejs, node, proofs)
        releases[version] = row

    baseline = versions / "v0.4.0/contract"
    runtime = replay(bundle, DEFAULT_FIXTURES, nodejs, node, 1, None, baseline)
    for name in ("runtime-9", "runtime-16"):
        check(f"{name} size budget", runtime["costs"][name]["parent_and_spend_bytes"] < 500_000, True)

    if "rebuilt_wasm" in releases[index["current"]]:
        rebuilt_runtime = replay(scratch / release.name, DEFAULT_FIXTURES, nodejs, node, 1, None, baseline)
        for key in ("template_id", "lock_sha256", "wasm", "transactions"):
            check(f"rebuilt runtime {key}", rebuilt_runtime[key], runtime[key])
        releases[index["current"]]["rebuilt_compatibility"] = rebuilt_runtime

    class AcceptanceFixtures(RuntimeChainGangTests):
        pass

    AcceptanceFixtures.node = node
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(AcceptanceFixtures)
    fixtures = unittest.TextTestRunner(verbosity=1).run(suite)
    check("runtime regression fixtures", fixtures.wasSuccessful(), True)

    # Generate the same canonical witnesses through the public WASM ABI used by callers.
    descriptor = read_json(bundle / "descriptor.json")
    helper = read_helper(bundle)
    wasm_hash = runtime["wasm_sha256"]
    interfaces = accept_runtime_interfaces(bundle, descriptor, wasm_hash, lock, nodejs, node, scratch,
                                            proofs["public-9"], prepare(helper, scalar_bytes(9), proofs["public-9"]))
    witnesses = {}
    for label, value, proof_name in ((9, 9, "public-9"), (16, 16, "public-16"), ("mismatch", 16, "public-9")):
        scalar, proof = scalar_bytes(value), proofs[proof_name]
        residue = prepare(helper, scalar, proof)
        witnesses[label] = assemble_witness(bundle, descriptor, wasm_hash, nodejs, lock, scalar, proof, residue)
    return {
        "status": "passed", "chain_gang": chain_metadata(), "bsv_node": node.version if node else None,
        "releases": releases, "runtime": runtime, "regression_test_methods": fixtures.testsRun,
        "interfaces": interfaces,
        "outpoint_and_multi_input": accept_outpoints(lock, witnesses, node),
        "funded_regtest": accept_funded_regtest(node, lock, lambda _parent, _draft, name: witnesses[name]) if node else None,
        "regtest_profile": os.environ.get("SCRIPT_LAB_REGTEST_PROFILE") if node else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chain-gang-only", action="store_true", help="omit BSV Node and funded regtest")
    parser.add_argument("--node", default="node", help="Node.js executable for WASM checks")
    args = parser.parse_args()
    check("chain-gang pin", chain_metadata()["commit"], CONTEXT_PIN)
    node = None
    if not args.chain_gang_only:
        if os.environ.get("SCRIPT_LAB_REGTEST_PROFILE") != "long-script":
            parser.error("run through tools/verify_node.sh --profile long-script, or pass --chain-gang-only")
        node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
        check("peerless, empty regtest", (node.call("getconnectioncount", []), node.call("getblockcount", [])), (0, 0))
        check("regtest Chronicle height", int(os.environ["SCRIPT_LAB_CHRONICLE_HEIGHT"]), ACTIVATION_HEIGHT)
    workspace = PROJECT / "workspace"
    workspace.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="bw6-acceptance-", dir=workspace) as scratch:
        print(json.dumps(accept(args.node, node, Path(scratch)), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
