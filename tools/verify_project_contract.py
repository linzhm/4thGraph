"""Verify project contract ABI cases or replay the public spends in a receipt."""

import argparse
from dataclasses import replace
from hashlib import new, sha256
import json
import os
from pathlib import Path
import sys

from fourthgraph.benchmark.validation import (ACTIVATION_HEIGHT, CONTEXT_PIN, NODE_FLAGS, SPEND_HEIGHT, UTXO_HEIGHT,
                                              Node, chain_metadata, chain_verdict)
from fourthgraph.bsv.script import push, without_codeseparators
from fourthgraph.bsv.transaction import CHRONICLE, SIGHASH_NONE, SIGHASH_SINGLE, SIGHASH_TYPES
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256, preimage_forkid, preimage_otda
from fourthgraph.workflow.forkid_lowering import LinkedContext
from fourthgraph.workflow.project_contract import ContractError, ProjectContract, wire_tx

ROOT = Path(__file__).resolve().parents[1]
RECEIPT_SCHEMA = "4thgraph.project-receipt/1"
REPLAY_SCHEMA = "4thgraph.project-replay/1"
FIXTURE_FUNDING = Input(b"\x77" * 32, 0)
FIXTURE_AMOUNT = 100_000
FIXTURE_FEE = 1_000
P384_INVERSE_FIXTURE = "p384-payment-hash160-inverse"
P384_GENERAL_FIXTURES = {"p384-payment", "p384-payment-hash160", P384_INVERSE_FIXTURE}
P384_FIXTURES = {"p384-ordinary"} | P384_GENERAL_FIXTURES
PAYMENT_FIXTURES = {
    "r1-ordinary": ("owner_hash160", 20, 65),
    "p384-ordinary": ("owner_sha256", 32, 97),
    "p384-payment": ("owner_sha256", 32, 97),
    "p384-payment-hash160": ("owner_hash160", 20, 97),
    P384_INVERSE_FIXTURE: ("owner_hash160", 20, 97),
}
SUCCESSFUL_CASE_STATUSES = {"Match", "Prepared", "Built", "Verified"}
CONSTRUCTION_RESULT_FIELDS = {"prepared", "script_sig", "script_pubkey"}


def canonical(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode()


def digest(value):
    return sha256(canonical(value)).hexdigest()


def diagnostic_value(value):
    encoded = canonical(value)
    if len(encoded) <= 140:
        return value
    return {"json_bytes": len(encoded), "sha256": sha256(encoded).hexdigest()}


class VerificationFailure(ValueError):
    def __init__(self, schema, status, detail, **context):
        super().__init__(detail)
        self.report = {"schema": schema, "status": "failed",
                       "diagnostic": {"status": status, "detail": detail, **context}}


def pinned_chain():
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"fixture requires chain-gang {CONTEXT_PIN}, got {engine}")
    return engine


def optional_bsv_node(enabled):
    if not enabled:
        return None
    if not os.environ.get("REGTEST_URL") or not os.environ.get("REGTEST_COOKIE"):
        raise ValueError("--with-bsv-node requires REGTEST_URL and REGTEST_COOKIE for a local regtest node")
    return Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])


def fixture_spec(manifest, host):
    package = host.package
    raw = (Path(manifest).resolve().parent / package["fixtures"]["file"]).read_bytes()
    if sha256(raw).hexdigest() != package["fixtures"]["sha256"]:
        raise ContractError("UnapprovedArtifact", "fixture bytes differ from local approval")
    cases = json.loads(raw)
    fixture = cases["fixture"]
    step_counts = {**dict.fromkeys(PAYMENT_FIXTURES, 1), "counter-successors": 2}
    if (package["fixture"] != fixture or fixture not in step_counts
            or type(cases["steps"]) is not int or cases["steps"] != step_counts[fixture]):
        raise ValueError("unsupported fixture or unexpected step count")
    if fixture in P384_GENERAL_FIXTURES:
        path = "ordinary-all"
    else:
        path, = package["paths"]
    slot, = package["parameters"]
    if fixture in PAYMENT_FIXTURES:
        name, size, _ = PAYMENT_FIXTURES[fixture]
        expected = ("ordinary-all", name, size, 1)
    else:
        expected = ("advance", "counter_u32_le", 5, 0)
    if (path, slot["name"], slot["length"], package["paths"][path]["signatures"]) != expected:
        raise ValueError("unsupported fixture path or parameter layout")
    return cases, fixture, path, slice(slot["offset"], slot["offset"] + slot["length"])


def initial_parent(template, slot, pubkey, fixture):
    lock = bytearray(template)
    if pubkey:
        commitment = sha256(pubkey).digest()
        if PAYMENT_FIXTURES[fixture][0] == "owner_hash160":
            commitment = new("ripemd160", commitment).digest()
        lock[slot] = commitment
    return Transaction((FIXTURE_FUNDING,), (Output(FIXTURE_AMOUNT, bytes(lock)),))


def fixture_candidate(parent, slot, fixture, step):
    prior = parent.outputs[0]
    if fixture in PAYMENT_FIXTURES:
        successor = b"\x51"
    else:
        # Evaluate the expected phase independently of WASM and the receipt.
        if int.from_bytes(prior.script[slot], "little") != step:
            raise ValueError("incorrect counter phase in actual parent")
        successor = prior.script[:slot.start] + (step + 1).to_bytes(slot.stop - slot.start, "little") + prior.script[slot.stop:]
    return Transaction((Input(parent.txid_wire(), 0),), (Output(prior.value - FIXTURE_FEE, successor),))


def check_engines(tx, parent, node):
    return {"chain_gang": chain_verdict(tx, [parent]),
            "bsv_node": "not_run" if node is None else node.verdicts(tx, [parent]) == [True]}


def spend_summary(parent, tx):
    return {"prevout": tx.inputs[0].outpoint().hex(), "previous_amount": parent.outputs[0].value,
            "txid": tx.txid(), "tx_bytes": len(tx.serialize()), "unlock_bytes": len(tx.inputs[0].script),
            "next_amount": tx.outputs[0].value}


def resolve(value, names):
    if isinstance(value, str) and value.startswith("$"):
        return names[value[1:]]
    if isinstance(value, dict):
        return {key:resolve(v,names) for key,v in value.items()}
    if isinstance(value, list):
        return [resolve(v,names) for v in value]
    return value


def patch(base, changes):
    if isinstance(changes,dict) and isinstance(base,dict):
        return {**base, **{k:patch(base.get(k),v) for k,v in changes.items()}}
    return changes


def test_keys(ephemeral, fixture):
    # Public, deterministic fixture keys. Never use them for a funded wallet.
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    curve = ec.SECP384R1() if fixture in P384_FIXTURES else ec.SECP256R1()
    key, other = ((ec.generate_private_key(curve) for _ in range(2)) if ephemeral else
                  (ec.derive_private_key(i, curve) for i in (7, 19)))
    def public(k):
        return k.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)
    def sign(message):
        sig = key.sign(message,ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True))
        if fixture in P384_FIXTURES:
            return sig
        return b"".join(x.to_bytes(32,"big") for x in utils.decode_dss_signature(sig))
    return public(key),public(other),sign


def case_failure(case, step, expected, actual, *, detail, engines):
    fields = expected.keys() | set(case.get("absent", [])) | {"status"}
    if expected["status"] not in SUCCESSFUL_CASE_STATUSES:
        fields |= CONSTRUCTION_RESULT_FIELDS
    observed = {key: diagnostic_value(actual[key]) for key in sorted(fields) if key in actual}
    wanted = {key: diagnostic_value(value) for key, value in expected.items()}
    return VerificationFailure(RECEIPT_SCHEMA, "fixture_failed", detail, case_id=case["id"],
                               step=step, entry=case["entry"], expected_status=expected["status"],
                               actual_status=actual.get("status"), expected=wanted, actual=observed,
                               expected_absent=case.get("absent", []), engines=engines)


def run_case(host, case, inputs, parent, candidate, signed, preimage, expected_unlock, changed, sign, verdicts, node):
    entry = case["entry"]

    def verify(actual):
        verdicts.update(check_engines(actual, parent, node))
        if node is not None and verdicts["chain_gang"] != verdicts["bsv_node"]:
            raise ValueError("independent engines disagree")
        return verdicts["chain_gang"]

    if entry == "host_spend":
        signer_calls = []

        def authorize(funding, tx, index, path, signing_digest):
            if (funding, tx, index, path, signing_digest) != (parent, candidate, 0, inputs["path"], hash256(preimage)):
                raise ValueError("unexpected signing request")
            signer_calls.append(signing_digest)
            return sign(signing_digest)

        try:
            completed = host.spend(parent, candidate, 0, inputs["path"], bytes.fromhex(inputs["pubkey"]), authorize, verify)
        except ContractError as exc:
            return {"status": exc.status, "signer_calls": len(signer_calls)}, signed
        if completed.inputs[0].script != expected_unlock:
            raise ValueError("actual witness differs from independent reference")
        return {"status": "Verified", "signer_calls": len(signer_calls)}, completed
    if entry == "verify_changed_output":
        if signed is None:
            raise ValueError("covered mutation requires the completed fixture spend")
        return {"status": "Verified" if verify(replace(signed, outputs=changed.outputs)) else "Rejected"}, signed
    if entry == "build_script_pubkey":
        try:
            lock = host.build_script_pubkey(inputs["template"], inputs["params"])
        except ContractError as exc:
            return {"status": exc.status}, signed
        return {"status": "Built", "script_pubkey_sha256": sha256(lock).hexdigest()}, signed
    return host.call(entry, inputs), signed


def verify_bundle(manifest, approval, node=None, *, ephemeral=False, include_io=False):
    engine = pinned_chain()
    host = ProjectContract(manifest, approval)
    package = host.package
    if package["fixture"] == "pels-settlement":
        return verify_settlement(manifest, host, engine, node, include_io=include_io)
    cases, fixture, path, slot = fixture_spec(manifest, host)
    is_payment = fixture in PAYMENT_FIXTURES
    pub, other, sign = test_keys(ephemeral, fixture)
    parent = initial_parent(host.template, slot, pub if is_payment else b"", fixture)
    coverage = None
    if fixture in P384_GENERAL_FIXTURES:
        coverage = p384_coverage(host, cases, parent, pub, node, sign=sign)
    rule = package["paths"][path]
    rows, steps = [], []
    for step in range(cases["steps"]):
        prior = parent.outputs[0]
        tx = fixture_candidate(parent, slot, fixture, step)
        changed = replace(tx, outputs=(replace(tx.outputs[0], value=tx.outputs[0].value - 1),))
        request = host.request(parent,tx,0,path,pub if is_payment else b"")
        pre = preimage_forkid(tx,0,prior.value,prior.script[rule["script_code_offset"]:],rule["mode"])
        prepared = {"candidate":sha256(tx.serialize()).hexdigest(), "input_index":0, "path":path, "mode":rule["mode"],
                    "outpoint":tx.inputs[0].outpoint().hex(),"preimage":pre.hex(),"digest":hash256(pre).hex()}
        signatures = [sign(hash256(pre))] if is_payment else []
        if fixture == "r1-ordinary":
            sys.path.insert(0,str(ROOT/"projects/p2pkh-r1/reference"))
            from signature import authorization, current_input_unlock
            from tx_engine import Tx
            auth = authorization(Tx.parse(tx.serialize()),0,prior.value,65)
            expected_unlock = current_input_unlock(auth,pub,signatures[0]).raw_serialize()
        elif fixture in P384_FIXTURES:
            sys.path.insert(0, str(ROOT / "projects/p2pkh-p384/reference"))
            from p384_payment import authorization, unlocking_script
            expected_unlock = unlocking_script(authorization(tx, 0, prior.value), pub, signatures[0],
                                               template="v" + package["template_version"])
        else:
            expected_unlock = push(pre)
        names = {"prepared":prepared, "other_key":other.hex(),"changed_tx":wire_tx(changed),
                 "parameters":prior.script[slot].hex(),"expected_unlock":expected_unlock.hex()}
        if fixture in P384_FIXTURES:
            names["changed_signature"] = sign(hash256(preimage_forkid(changed, 0, prior.value,
                                                                      prior.script[rule["script_code_offset"]:], rule["mode"]))).hex()
            names["script_pubkey_sha256"] = sha256(prior.script).hexdigest()
        signed = None
        for case in cases["cases"]:
            entry = case["entry"]
            inputs = dict(request)
            if entry == "build_script_sig":
                inputs.update(prepared=prepared,authorizations=[s.hex() for s in signatures])
            elif entry == "build_script_pubkey":
                inputs = {"template": package["profile"] + "@" + package["template_version"],
                          "params": {package["parameters"][0]["name"]: prior.script[slot].hex()}}
            inputs = patch(inputs, resolve(case.get("patch",{}),names))
            expected = resolve(case["expect"],names)
            verdicts = {}
            try:
                result, signed = run_case(host, case, inputs, parent, tx, signed, pre, expected_unlock,
                                          changed, sign, verdicts, node)
                if not isinstance(result, dict) or not isinstance(result.get("status"), str):
                    raise ValueError("case returned no result status")
            except (ValueError, KeyError, TypeError, OSError, RuntimeError, ImportError) as exc:
                actual = {"status": getattr(exc, "status", type(exc).__name__)}
                raise case_failure(case, step, expected, actual, detail=diagnostic_value(str(exc)), engines=verdicts) from exc
            passed = all(result.get(k)==v for k,v in expected.items()) and all(k not in result for k in case.get("absent", []))
            if expected["status"] not in SUCCESSFUL_CASE_STATUSES:
                passed = passed and CONSTRUCTION_RESULT_FIELDS.isdisjoint(result)
            if not passed:
                raise case_failure(case, step, expected, result, detail="case differs from fixture expectation", engines=verdicts)
            row = {"id":case["id"],"step":step,"entry":entry,"expected_status":expected["status"],
                   "actual_status":result["status"],"passed":passed, "input_sha256":digest(inputs),
                   "result_sha256":digest(result),"engines":verdicts}
            if include_io:
                row.update(input=inputs, expected=expected, actual=result)
            rows.append(row)
        if signed is None:
            raise ValueError("path did not produce a verified transaction")
        steps.append({**spend_summary(parent,signed), "raw_tx":signed.serialize().hex(),
                      "parent_tx":parent.serialize().hex()})
        parent = signed
    report = {"schema":RECEIPT_SCHEMA,"profile":package["profile"],"template":package["template_version"],
            "path":path, "manifest_sha256":approval,"module_sha256":package["module"]["sha256"],
            "template_sha256":package["script"]["sha256"],"fixture_sha256":package["fixtures"]["sha256"],
            "fixture_key":("ephemeral" if ephemeral else "fixed-public-test-key") if is_payment else "not_applicable",
            "public_key":pub.hex() if is_payment else None,
            "verification_sources":{str(f.relative_to(ROOT)):sha256(f.read_bytes()).hexdigest() for f in
                                    (Path(__file__).resolve(), ROOT/"src/fourthgraph/workflow/project_contract.py",
                                     ROOT/"src/fourthgraph/workflow/contract_runtime.mjs", ROOT/"src/fourthgraph/benchmark/validation.py")},
            "verification_level":"dual-engine" if node is not None else "chain-only",
            "node_version":node.version if node else None, "chain_gang":engine,"flags":NODE_FLAGS,"utxo_height":UTXO_HEIGHT,
            "spend_height":SPEND_HEIGHT,"activation_height":ACTIVATION_HEIGHT,"cases":rows,"steps":steps,"status":"passed"}
    if coverage is not None:
        report["coverage"] = coverage
    return report


def receipt_hex(value, field, **context):
    if isinstance(value, str):
        try:
            raw = bytes.fromhex(value)
            if raw and raw.hex() == value:
                return raw
        except ValueError:
            pass
    raise VerificationFailure(REPLAY_SCHEMA, "invalid_receipt", "expected nonempty canonical hex", field=field, **context)


def receipt_tx(row, field, step):
    raw = receipt_hex(row.get(field), field, step=step)
    try:
        return Transaction.parse(raw)
    except ValueError as exc:
        raise VerificationFailure(REPLAY_SCHEMA, "invalid_transaction", str(exc), field=field, step=step) from exc


def require_fields(received, expected, status, **context):
    for field, wanted in expected.items():
        actual = received.get(field)
        if field not in received or type(actual) is not type(wanted) or actual != wanted:
            raise VerificationFailure(REPLAY_SCHEMA, status, "field differs from replay expectation", field=field,
                                      expected=diagnostic_value(wanted), actual=diagnostic_value(actual), **context)


def check_witness(script, prepared, pubkey, step, fixture):
    prefix = push(bytes.fromhex(prepared["preimage"]))
    if fixture in P384_FIXTURES:
        width = 193 if fixture == P384_INVERSE_FIXTURE else 241
        head = prefix + bytes([76, width]) + pubkey
        selector = 0x51 if prepared.get("companion") else 0
        matched = script.startswith(head) and len(script) == len(prefix) + 2 + width + 1 and script[-1] == selector
    elif pubkey:
        # The ordinary path carries exactly the public key, raw signature, inverse and OP_0.
        prefix += push(pubkey)
        tail = script[len(prefix):]
        matched = script.startswith(prefix) and len(tail) == 99 and tail[0] == 64 and tail[65] == 32 and tail[-1] == 0
    else:
        matched = script == prefix
    if not matched:
        raise VerificationFailure(REPLAY_SCHEMA, "witness_mismatch", "actual witness does not bind the prepared candidate and path", step=step)


def replay_receipt(manifest, approval, receipt, node=None, *, public_key=None):
    """Validate actual fixture spends. Optional public_key is the locally selected owner key.

    This replays the transaction steps only. Historical case results and engine claims
    do not contribute to acceptance. No key generation, signing or assembly is performed.
    """
    host = ProjectContract(manifest, approval)
    if host.package["fixture"] == "pels-settlement":
        if public_key is not None:
            raise ContractError("UnexpectedPublicKey", "settlement has no wallet owner key")
        return replay_settlement(manifest, host, receipt, node)
    cases, fixture, path, slot = fixture_spec(manifest, host)
    package = host.package
    bindings = {"schema": RECEIPT_SCHEMA, "manifest_sha256": approval, "profile": package["profile"],
                "template": package["template_version"], "path": path,
                "module_sha256": package["module"]["sha256"], "template_sha256": package["script"]["sha256"],
                "fixture_sha256": package["fixtures"]["sha256"]}
    if not isinstance(receipt, dict):
        raise VerificationFailure(REPLAY_SCHEMA, "invalid_receipt", "receipt must be an object")
    require_fields(receipt, bindings, "receipt_binding_mismatch")
    steps = receipt.get("steps")
    if not isinstance(steps, list) or len(steps) != cases["steps"]:
        raise VerificationFailure(REPLAY_SCHEMA, "step_count_mismatch", "receipt must contain every approved fixture step",
                                  expected=cases["steps"], actual=len(steps) if isinstance(steps, list) else None)
    pubkey = b""
    if fixture in PAYMENT_FIXTURES:
        pubkey = receipt_hex(receipt.get("public_key"), "public_key")
        if len(pubkey) != PAYMENT_FIXTURES[fixture][2] or pubkey[0] != 4:
            raise VerificationFailure(REPLAY_SCHEMA, "invalid_receipt", "expected an uncompressed fixture public key", field="public_key")
        if public_key is not None and pubkey != public_key:
            raise VerificationFailure(REPLAY_SCHEMA, "owner_mismatch", "receipt key differs from the locally selected public key")
    else:
        require_fields(receipt, {"public_key": None}, "receipt_binding_mismatch")
        if public_key is not None:
            raise VerificationFailure(REPLAY_SCHEMA, "unexpected_public_key", "approved fixture has no wallet owner key")

    engine = pinned_chain()
    previous = None
    observed = []
    for step, row in enumerate(steps):
        if not isinstance(row, dict):
            raise VerificationFailure(REPLAY_SCHEMA, "invalid_receipt", "step must be an object", step=step)
        parent = receipt_tx(row, "parent_tx", step)
        signed = receipt_tx(row, "raw_tx", step)
        if previous is not None and parent != previous:
            raise VerificationFailure(REPLAY_SCHEMA, "phase_mismatch", "parent must be the previous verified transaction", step=step)
        if len(parent.outputs) != 1 or not host.matches(parent.outputs[0].script):
            raise VerificationFailure(REPLAY_SCHEMA, "template_mismatch", "actual parent does not carry the approved lock template", step=step)
        if step == 0:
            expected_parent = initial_parent(host.template, slot, pubkey, fixture)
            if pubkey and parent.outputs[0].script[slot] != expected_parent.outputs[0].script[slot]:
                raise VerificationFailure(REPLAY_SCHEMA, "owner_mismatch", "public key does not own the actual lock", step=step)
            if parent != expected_parent:
                raise VerificationFailure(REPLAY_SCHEMA, "funding_mismatch", "actual funding amount, framing or template parameters differ from the fixture", step=step)
        if len(signed.inputs) != 1 or len(signed.outputs) != 1:
            raise VerificationFailure(REPLAY_SCHEMA, "candidate_mismatch", "fixture requires one input and one output", step=step)
        candidate = signed.with_script(0, b"")
        if candidate != fixture_candidate(parent, slot, fixture, step):
            raise VerificationFailure(REPLAY_SCHEMA, "candidate_mismatch", "outpoint, successor or unsigned bytes differ from the approved fixture", step=step)
        summary = spend_summary(parent, signed)
        require_fields(row, summary, "step_binding_mismatch", step=step)
        try:
            recognized = host.recognize(parent, 0, pubkey)
            if not isinstance(recognized, dict):
                raise ContractError("InvalidResult", "approved module returned no recognition result")
            if recognized.get("status") != "Match" or recognized.get("parameters") != parent.outputs[0].script[slot].hex():
                raise ContractError(recognized.get("status", "InvalidResult"), "approved module did not recognize the actual lock and parameters")
            prepared = host.prepare(parent, candidate, 0, path, pubkey)
        except (ContractError, KeyError, TypeError) as exc:
            raise VerificationFailure(REPLAY_SCHEMA, "contract_mismatch", diagnostic_value(str(exc)), step=step,
                                      actual_status=getattr(exc, "status", type(exc).__name__)) from exc
        check_witness(signed.inputs[0].script, prepared, pubkey, step, fixture)
        try:
            verdicts = check_engines(signed, parent, node)
        except (ValueError, OSError, RuntimeError, ImportError) as exc:
            raise VerificationFailure(REPLAY_SCHEMA, "engine_error", diagnostic_value(str(exc)), step=step) from exc
        if verdicts["chain_gang"] is not True or (node is not None and verdicts["bsv_node"] is not True):
            status = "engine_disagreement" if node is not None and verdicts["chain_gang"] != verdicts["bsv_node"] else "engine_rejected"
            raise VerificationFailure(REPLAY_SCHEMA, status, "independent verification rejected the actual signed spend",
                                      step=step, engines=verdicts)
        observed.append({**summary, "step": step, "input_index": prepared["input_index"],
                         "candidate_sha256": prepared["candidate"], "coverage": prepared["mode"], "engines": verdicts})
        previous = signed
    report = {**bindings, "schema": REPLAY_SCHEMA, "receipt_schema": RECEIPT_SCHEMA, "status": "passed",
            "verification_level": "chain-only" if node is None else "dual-engine", "scope": "fixture_transactions",
            "receipt_payload_sha256": digest(receipt), "public_key": pubkey.hex() if pubkey else None, "steps": observed,
            "local_public_key_checked": public_key is not None,
            "node_version": node.version if node is not None else None, "chain_gang": engine,
            "flags": NODE_FLAGS, "utxo_height": UTXO_HEIGHT, "spend_height": SPEND_HEIGHT, "activation_height": ACTIVATION_HEIGHT}
    if fixture in P384_GENERAL_FIXTURES:
        report["coverage"] = p384_coverage(host, cases, parent, pubkey, node, recorded=receipt.get("coverage"))
    return report


def p384_coverage(host, cases, parent, pub, node, *, sign=None, recorded=None):
    """Replay the normal and unpaired paths at a nonzero input index, with output mutations."""
    definitions = cases["coverage"]
    paths = host.package["paths"]
    fixture = host.package["fixture"]
    template_version = "v" + host.package["template_version"]
    normal = {case["path"]: case["mode"] for case in definitions if not case.get("unpaired")}
    unpaired_modes = {case["mode"] for case in definitions if case.get("unpaired")}
    if (normal != {name: rule["mode"] for name, rule in paths.items()} or set(normal.values()) != SIGHASH_TYPES
            or unpaired_modes != {0x43, 0x63, 0xc3, 0xe3} or len(definitions) != 16):
        raise ValueError("P-384 fixture must cover each approved mode and both unpaired SINGLE families")
    if sign is None and (not isinstance(recorded, list) or len(recorded) != len(definitions)):
        raise VerificationFailure(REPLAY_SCHEMA, "step_count_mismatch", "receipt must include all P-384 coverage cases")
    sys.path.insert(0, str(ROOT / "projects/p2pkh-p384/reference"))
    from p384_payment import authorization, unlocking_script

    sponsor = Transaction((Input(b"\x95" * 32, 0),), (Output(10_000, b"\x51"),))
    funding = (sponsor, parent)
    inputs = (Input(sponsor.txid_wire(), 0, sequence=11), Input(parent.txid_wire(), 0, sequence=12))
    result = []
    for step, case in enumerate(definitions):
        path, mode = case["path"], case["mode"]
        if normal.get(path) != mode:
            raise ValueError("unpaired fixture mode differs from its approved path")
        is_otda, base = bool(mode & CHRONICLE), mode & 31
        unpaired = case.get("unpaired", False)
        outputs = (Output(109_000, b"\x51"),) if unpaired else (Output(6_000, b"\x51"), Output(103_000, b"\x51"))
        candidate = Transaction(inputs, outputs, locktime=7)
        auth = authorization(candidate, 1, parent.outputs[0].value, mode)
        prepared = host.prepare(parent, candidate, 1, path, pub, chronicle_active=is_otda)
        if (prepared["preimage"] != auth.preimage.hex() or prepared["digest"] != auth.digest().hex()
                or prepared.get("companion", False) != auth.companion):
            raise ValueError(f"prepared {path} differs from the P-384 reference")
        def verify(tx, expected):
            if chain_verdict(tx, funding) is not expected or (node is not None and node.verdicts(tx, funding) != [True, expected]):
                raise ValueError(f"independent engine disagrees for {path} with expected result {expected}")
            return expected

        if sign is None:
            row = recorded[step]
            if not isinstance(row, dict):
                raise VerificationFailure(REPLAY_SCHEMA, "invalid_receipt", "coverage case must be an object", step=step)
            require_fields(row, {"path": path, "mode": mode, "unpaired": unpaired}, "step_binding_mismatch", step=step)
            signed = receipt_tx(row, "raw_tx", step)
            if len(signed.inputs) != 2 or signed.with_script(1, b"") != candidate:
                raise VerificationFailure(REPLAY_SCHEMA, "candidate_mismatch", "coverage transaction differs from its fixture", step=step)
        else:
            der = sign(auth.digest())
            signed = host.spend(parent, candidate, 1, path, pub, lambda *_: der, lambda tx: verify(tx, True),
                                chronicle_active=is_otda)
            if signed.inputs[1].script != unlocking_script(auth, pub, der, template=template_version):
                raise ValueError(f"WASM witness for {path} differs from the P-384 reference")
            if mode == 0x42:
                changed = replace(candidate, outputs=(replace(outputs[0], value=outputs[0].value - 1), outputs[1]))
                request = host.request(parent, changed, 1, path, pub)
                built = host.call("build_script_sig", {**request, "prepared": prepared, "authorizations": [der.hex()]})
                if built["status"] != "CandidateMismatch":
                    raise ValueError("WASM built scriptSig for a different candidate with a matching NONE digest")
        check_witness(signed.inputs[1].script, prepared, pub, step, fixture)
        if sign is None:
            verify(signed, True)
        for index, output in enumerate(outputs):
            mutated = outputs[:index] + (replace(output, value=output.value - 1),) + outputs[index + 1:]
            verify(replace(signed, outputs=mutated), base == SIGHASH_NONE or (base == SIGHASH_SINGLE and index != 1))
        result.append({"path": path, "mode": mode, "unpaired": unpaired, "raw_tx": signed.serialize().hex(),
                       "chain_gang": True, "bsv_node": True if node is not None else "not_run"})
    return result


def settlement_inputs(manifest, host):
    package = host.package
    raw = (Path(manifest).resolve().parent / package["fixtures"]["file"]).read_bytes()
    if sha256(raw).hexdigest() != package["fixtures"]["sha256"]:
        raise ContractError("UnapprovedArtifact", "fixture bytes differ from local approval")
    config = json.loads(raw)
    paths = tuple(config["paths"])
    if paths != ("bip143", "otda") or set(package["paths"]) != set(paths) or config["fixture"] != "pels-settlement":
        raise ValueError("settlement fixture requires both approved paths")
    constraints = package["forth_inputs"]["settlement_policy"]["constraints"]
    parent = Transaction((FIXTURE_FUNDING,), (Output(config["previous_amount"], host.template),), version=2)
    outputs = tuple(Output(row["satoshis"], bytes.fromhex(row["script_hex"])) for row in constraints["outputs"])
    candidate = Transaction((Input(parent.txid_wire(), 0),), outputs, version=2, locktime=constraints["locktime"])
    return paths, parent, candidate


def settlement_witness(host, path, parent, candidate):
    rule = host.package["paths"][path]
    prev = parent.outputs[0]
    code = prev.script[rule["script_code_offset"]:]
    mode = {"bip143": 0x41, "otda": 0x61}[path]
    if rule["mode"] != mode:
        raise ContractError("InvalidManifest", "settlement path does not bind its sighash family")
    if mode == 0x61:
        code = without_codeseparators(code)
        preimage = preimage_otda(candidate, 0, code, mode)
    else:
        preimage = preimage_forkid(candidate, 0, prev.value, code, mode)
    return push(LinkedContext(code, mode, len(candidate.outputs)).pack(preimage))


def settlement_identity(host):
    package = host.package
    return {"manifest_sha256": host.digest, "profile": package["profile"], "template": package["template_version"],
            **{key + "_sha256": package[name]["sha256"] for key, name in (
                ("module", "module"), ("template", "script"), ("fixture", "fixtures"))}}


def verify_settlement(manifest, host, engine, node, *, include_io=False):
    from fourthgraph.bsv.chain_gang import validate_at_heights

    paths, parent, candidate = settlement_inputs(manifest, host)
    prepared = {path: host.prepare(parent, candidate, 0, path) for path in paths}
    cases = []

    def expect(label, actual, required):
        if actual != required:
            raise ValueError(f"{label}: expected {required}, got {actual}")
        cases.append({"id": label, "actual_status": actual, "expected_status": required, "passed": True})

    expect("recognized", host.recognize(parent, 0)["status"], "Match")
    other = replace(parent, outputs=(replace(parent.outputs[0], script=b"\x51"),))
    expect("wrong_template", host.recognize(other, 0)["status"], "NoMatch")
    try:
        host.prepare(other, candidate, 0, paths[0])
    except ContractError as exc:
        expect("wrong_parent", exc.status, "CandidateMismatch")
    else:
        raise ValueError("host accepted a different parent")
    steps = []
    for path, other_path in zip(paths, paths[::-1], strict=True):
        request = host.request(parent, candidate, 0, path)
        for label, changes, expected in (
            ("swapped_path", {"prepared": prepared[other_path], "authorizations": []}, "CandidateMismatch"),
            ("changed_coverage", {"prepared": {**prepared[path], "mode": prepared[other_path]["mode"]},
                                  "authorizations": []}, "CandidateMismatch"),
            ("unexpected_authorization", {"prepared": prepared[path], "authorizations": ["01"]}, "InvalidAuthorization"),
        ):
            expect(f"{path}.{label}", host.call("build_script_sig", {**request, **changes})["status"], expected)
        invalid = replace(candidate, outputs=candidate.outputs[::-1])
        expect(f"{path}.wrong_outputs", host.call("prepare_spend", host.request(parent, invalid, 0, path))["status"],
               "InvalidSuccessor")
        expected = settlement_witness(host, path, parent, candidate)
        signed = host.spend(parent, candidate, 0, path, b"", None,
                           lambda tx: all(v is not False for v in check_engines(tx, parent, node).values()))
        if signed.inputs[0].script != expected:
            raise ValueError("settlement witness differs from independent assembly")
        if path == "otda":
            try:
                validate_at_heights(signed, (parent,), spend_height=SPEND_HEIGHT,
                                    activation_height=SPEND_HEIGHT + 1, utxo_heights=(UTXO_HEIGHT,))
            except ValueError as error:
                if str(error) != "Error evaluating the script `SIGHASH_CHRONICLE before activation`":
                    raise
                expect("otda.before_activation", "Rejected", "Rejected")
            else:
                raise ValueError("chain-gang accepted OTDA before activation")
        step = {"path": path, **spend_summary(parent, signed), "parent_tx": parent.serialize().hex(),
                "raw_tx": signed.serialize().hex()}
        if include_io:
            step["prepared"] = prepared[path]
        steps.append(step)
    return {"schema": RECEIPT_SCHEMA, "status": "passed", **settlement_identity(host),
            "steps": steps, "cases": cases, "public_key": None, "chain_gang": engine,
            "verification_level": "dual-engine" if node else "chain-only"}


def replay_settlement(manifest, host, receipt, node):
    expected = {"schema": RECEIPT_SCHEMA, **settlement_identity(host)}
    require_fields(receipt, expected, "receipt_binding_mismatch")
    paths, parent, candidate = settlement_inputs(manifest, host)
    steps = receipt["steps"]
    if tuple(step["path"] for step in steps) != paths:
        raise ValueError("receipt must contain each approved path in order")
    engine = pinned_chain()
    observed = []
    for path, step in zip(paths, steps, strict=True):
        signed = receipt_tx(step, "raw_tx", path)
        actual_parent = receipt_tx(step, "parent_tx", path)
        if actual_parent != parent or signed.with_script(0, b"") != candidate:
            raise ValueError("settlement receipt does not spend the approved fixture parent and candidate")
        if signed.inputs[0].script != settlement_witness(host, path, parent, candidate):
            raise ValueError("settlement receipt witness does not bind its path")
        verdicts = check_engines(signed, parent, node)
        if any(verdict is False for verdict in verdicts.values()):
            raise ValueError("independent verification rejected settlement")
        observed.append({"path": path, **spend_summary(parent, signed), "engines": verdicts})
    return {**expected, "schema": REPLAY_SCHEMA, "status": "passed", "steps": observed,
            "chain_gang": engine, "verification_level": "dual-engine" if node else "chain-only"}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("manifest", type=Path)
    cli.add_argument("--approved-sha256", required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--include-io", action="store_true")
    cli.add_argument("--smoke", action="store_true", help="use fresh in-memory keys for payment fixtures")
    cli.add_argument("--replay", metavar="RECEIPT", type=Path, help="validate signed spends without generating keys or calling a signer")
    engines = cli.add_mutually_exclusive_group()
    engines.add_argument("--with-bsv-node", action="store_true", help="also verify on the configured local BSV Node")
    engines.add_argument("--chain-only", action="store_true", help="explicitly select the default chain-gang-only replay")
    cli.add_argument("--public-key", metavar="HEX", help="in payment replay, require this locally selected public key")
    args = cli.parse_args(argv)
    if args.replay is None and (args.chain_only or args.public_key is not None):
        cli.error("--chain-only and --public-key require --replay")
    if args.replay is not None and (args.smoke or args.include_io):
        cli.error("--replay cannot be combined with --smoke or --include-io")
    if args.replay is not None and args.output.resolve() == args.replay.resolve():
        cli.error("replay output must be distinct from the source receipt")

    schema = REPLAY_SCHEMA if args.replay is not None else RECEIPT_SCHEMA
    try:
        node = optional_bsv_node(args.with_bsv_node)
        if args.replay is None:
            report = verify_bundle(args.manifest, args.approved_sha256, node, ephemeral=args.smoke, include_io=args.include_io)
        else:
            receipt = json.loads(args.replay.read_bytes())
            pubkey = receipt_hex(args.public_key, "public_key") if args.public_key is not None else None
            report = replay_receipt(args.manifest, args.approved_sha256, receipt, node, public_key=pubkey)
    except VerificationFailure as exc:
        report = exc.report
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, ImportError) as exc:
        report = VerificationFailure(schema, getattr(exc, "status", type(exc).__name__), diagnostic_value(str(exc))).report

    if report["status"] == "failed":
        report["requested_verification_level"] = "dual-engine" if args.with_bsv_node else "chain-only"
        if args.replay is not None:
            report["verification_level"] = report["requested_verification_level"]
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if report["status"] == "failed":
        print(json.dumps(report, sort_keys=True), file=sys.stderr)
        return 1
    if args.replay is not None:
        print(json.dumps({"profile": report["profile"], "status": report["status"], "steps": len(report["steps"]),
                          "verification_level": report["verification_level"], "report_sha256": sha256(args.output.read_bytes()).hexdigest()}))
    else:
        print(json.dumps({"profile": report["profile"], "passed": len(report["cases"]), "steps": len(report["steps"]),
                          "receipt_sha256": sha256(args.output.read_bytes()).hexdigest()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
