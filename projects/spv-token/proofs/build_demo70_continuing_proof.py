"""Replay issued transfers, burns or management with a required same-spend proof."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from time import perf_counter

from build_demo70_same_spend import (
    ACCEPTANCE, FIELDS, LINKER, checksum, command, compile_and_setup, limb_values, link_lock, read, require, write,
)
from demo70_prover_manifest import CONTINUING as CIRCUIT, MERGE as MERGE_CIRCUIT, build_manifest

VERIFIER_SATS = 1000
MAX_SATOSHIS = 2_100_000_000_000_000
MERGE_TOKEN_FEE = 500
BURN_DOMAIN = "4thGraph/demo70/burn/v1"
FREEZE, UNFREEZE = b"FZ", b"UF"
PROJECT = ACCEPTANCE.parent
ROOT = PROJECT.parents[1]


def apply_fee_budget(profile, budget):
    fields = {"companion_satoshis", "companion_funding_fee_satoshis", "issuance_anchor_satoshis", "issuance_right_satoshis"}
    optional = {"issuance_anchor_funding_fee_satoshis", "setup_fee_satoshis"}
    require(isinstance(budget, dict) and fields <= budget.keys() <= fields | optional
            and all(type(value) is int and 0 < value <= MAX_SATOSHIS for value in budget.values()),
            "the fee budget requires the four pinned amounts and supports optional anchor funding and setup fees")
    anchor, right = budget["issuance_anchor_satoshis"], budget["issuance_right_satoshis"]
    require(anchor > right > profile["previous_satoshis"], "the anchor and right must leave positive issuance fees")
    profile.update(id="demo-70-issued-proof-managed-p2pkh-budget-v1", bootstrap_sats=anchor, right_sats=right,
                   proof_funding_satoshis=budget["companion_satoshis"])


def export_operator_operations(out, report):
    from fourthgraph.bsv.script import script_operations
    from fourthgraph.bsv.transaction import Transaction

    def der(push):
        require(push[0] == len(push) - 1 and push[-1] == 0x41, "expected a direct push of a ForkID ALL signature")
        return push[1:-1].hex()

    operations = {}
    if "lineages" in report:
        stages = [(name, "transfer", "holder") for name in ("split-a", "split-b", "transfer-a", "transfer-b")]
        if "merge" in report["cases"]:
            stages.append(("merge", "merge", None))
        if "onward-payment" in report["cases"]:
            stages.append(("onward-payment", "transfer", "holder"))
    else:
        stages = [("first-payment", "transfer", "holder"), ("freeze-carol", "freeze", "manager"),
                  ("unfreeze-carol", "unfreeze", "manager"), ("restored-holder-transfer", "transfer", "holder")]
    if "burn" in report:
        stages += [("partial-burn", "burn", "holder"), ("full-burn", "burn", "holder")]
    for name, action, role in stages:
        request = read(out / report["cases"][name]["spend_request"])
        signed = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
        *tokens, verifier = signed.inputs
        sponsor_signature, _, packet = script_operations(verifier.script)
        require(packet[0] == 0x4d and int.from_bytes(packet[1:3], "little") == len(packet) - 3,
                "expected one canonical proof data push")
        inputs = [{"transaction": parent, "vout": token.vout}
                  for parent, token in zip(request["parents"][:-1], tokens, strict=True)]
        intent = {"verifier": request["parents"][-1]}
        if action == "merge":
            intent["inputs"] = inputs
            holders = ("holder-left", "holder-right")
        else:
            intent["token"], = inputs
            holders = (role,)
        signatures = {holder: der(next(script_operations(token.script)))
                      for holder, token in zip(holders, tokens, strict=True)}
        signatures["sponsor"] = der(sponsor_signature)
        if action in {"transfer", "merge"}:
            state = signed.outputs[0].script[1:35]
            intent["recipient"] = {"owner": state[:33].hex(), "units": state[33]}
        elif action == "burn":
            burn_stage = "partial" if name == "partial-burn" else "full"
            intent["burn"] = {"units": report["burn"][burn_stage]["burned_units"]}
        material = {"action": action, "intent": intent, "signatures": signatures,
                    "proof": {"packet": packet[3:].hex(), "public_signals": read(out / f"{name}.public.json")},
                    "context": {"spend_height": request["spend_height"], "input_heights": request["utxo_heights"]}}
        path = out / f"{name}.operator.json"
        write(path, material)
        operations[name] = path.name
    return operations


def run(args):
    from ecdsa.util import sigencode_der_canonize
    from fourthgraph.bsv.pushtx import PUBLIC
    from fourthgraph.bsv.script import asm, push, script_operations
    from fourthgraph.bsv.spend_validation import validate_spend
    from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, blob, hash256, preimage_all
    from fourthgraph.verification.bls12381.verifier import public_signals
    from demo70_issued_fixture import compile_lock, construct_dual_issuance, construct_issuance, dual_issuer_profile, issuer_profile
    from lifecycle_profile import digest, fixture_key

    out = args.output
    out.mkdir()
    os.environ["PYTHONPATH"] = str(args.toolchain / "src")
    regtest = None
    wallet_views = {}
    manifest = read(ACCEPTANCE / "lifecycle-profile.json")
    profile = dual_issuer_profile(manifest) if args.dual_issuance else issuer_profile(manifest)
    profile.update({
        "continuation": "same_token_and_required_proof_companion_v1",
        "proof_funding_role": "proof-funding", "proof_funding_satoshis": VERIFIER_SATS,
    })
    if args.dual_issuance:
        profile["burn_record_domain"] = BURN_DOMAIN
        if args.include_merge:
            profile.update(id="demo-70-dual-issued-merge-proof-v1", merge_circuit=MERGE_CIRCUIT,
                           merge_layout="two-token-inputs-and-proof-companion-v1",
                           merge_token_fee=MERGE_TOKEN_FEE)
        if args.full_lifecycle:
            profile["id"] = "demo-70-dual-issued-lifecycle-proof-v1"
            # Leave enough satoshis in the 39-unit output for both burn deductions and the refund.
            for right in profile["rights"]:
                right["mint_sats"] += 500
    else:
        profile["id"] = "demo-70-issued-continuing-proof-v1"
    if args.burn_lifecycle:
        profile.update(id="demo-70-issued-proof-burn-v1", burn_record_domain=BURN_DOMAIN)
    manager = fixture_key("manager")
    manager_key = manager.verifying_key.to_string("compressed")
    if args.management_lifecycle:
        profile.update(id="demo-70-issued-proof-managed-v1", burn_record_domain=BURN_DOMAIN,
                       manager_key=manager_key.hex(), state_encoding="owner33-signed-magnitude-units-v1")
        if args.signed_funding:
            profile.update(id="demo-70-issued-proof-managed-p2pkh-v1", companion_funding="signed-p2pkh-v1")
    budget = read(args.fee_budget) if args.fee_budget else None
    if args.fee_budget is not None:
        apply_fee_budget(profile, budget)
    verifier_sats = profile["proof_funding_satoshis"]
    if args.regtest:
        from demo70_regtest import ManagedRegtest

        verifier_outputs = 8 if args.full_lifecycle else 6 if args.include_burns else 5 if args.include_merge else 4
        funding = budget or {}
        regtest = ManagedRegtest(profile["bootstrap_sats"], verifier_sats, verifier_outputs=verifier_outputs,
                                 signed_funding=args.signed_funding,
                                 verifier_funding_fee=funding.get("companion_funding_fee_satoshis", 2_000),
                                 anchor_funding_fee=funding.get("issuance_anchor_funding_fee_satoshis", 1_000),
                                 setup_fee=funding.get("setup_fee_satoshis", 1_000))
    identity = bytes.fromhex(digest(profile))
    sponsor = fixture_key(profile["proof_funding_role"])
    sponsor_pubkey = sponsor.verifying_key.to_string("compressed")
    suffix = push(sponsor_pubkey) + asm("OP_CHECKSIGVERIFY") + push(PUBLIC) + asm("OP_CHECKSIG")
    draft_template = Transaction((Input(bytes(32), 0), Input(bytes(32), 0)), ())
    template = bytearray(preimage_all(draft_template, 1, verifier_sats, suffix))
    require(len(template) == 227, "unexpected compact preimage width")
    template[4:36] = bytes(32)
    template[187:219] = bytes(32)  # No verifier-key dependent output bytes enter the R1CS.
    zkey, vk, dimensions, params = compile_and_setup(args, out, template, identity, circuit=CIRCUIT)
    verifier, linker = link_lock(args.toolchain, out, vk, suffix, {
        "policy-packet": b"".join(value.to_bytes(16, "little") for value in limb_values(identity)),
        "holder-key": sponsor_pubkey, "binding-key": PUBLIC,
    }, source="token-proof-companion.fth", entry="continuing-proof-companion")
    script_code_offset = len(verifier) - len(suffix)
    require(tuple(script_operations(verifier[:script_code_offset]))[-1] == asm("OP_CODESEPARATOR"),
            "companion lacks its compact signing anchor")
    verifier_field_hash = sha256(blob(verifier)).digest()
    source, entry = ("token-proof-burns.fth", "continuing-proof-burn-token") if args.burn_lifecycle or args.dual_issuance else (
        "token-proof-successors.fth", "continuing-proof-token")
    pins = {"policy-digest": identity, "verifier-script-field-sha256": verifier_field_hash}
    if args.management_lifecycle:
        source, entry = "token-proof-management.fth", "continuing-proof-managed-token"
        if args.signed_funding:
            source, entry = "token-proof-managed-funding.fth", "continuing-proof-managed-funded-token"
            if budget is not None:
                source, entry = "token-proof-managed-budget.fth", "continuing-proof-managed-budgeted-token"
                pins["verifier-satoshis"] = verifier_sats.to_bytes(8, "little")
        pins["manager-key"] = manager_key
    merge_verifier = None
    if args.include_merge:
        merge_dir = out / "merge"
        merge_dir.mkdir()
        draft = Transaction((Input(bytes(32), 0), Input(bytes(32), 0), Input(bytes(32), 0)), ())
        merge_template = bytearray(preimage_all(draft, 2, VERIFIER_SATS, suffix))
        require(len(merge_template) == 227, "unexpected merge preimage width")
        merge_template[4:36] = bytes(32)
        merge_template[187:219] = bytes(32)
        merge_zkey, merge_vk, merge_dims, merge_params = compile_and_setup(
            args, merge_dir, merge_template, identity, circuit=MERGE_CIRCUIT)
        merge_verifier, merge_linker = link_lock(args.toolchain, merge_dir, merge_vk, suffix, {
            "policy-packet": b"".join(value.to_bytes(16, "little") for value in limb_values(identity)),
            "holder-key": sponsor_pubkey, "binding-key": PUBLIC,
        }, source="token-proof-companion.fth", entry="continuing-proof-companion")
        source, entry = "token-proof-merge.fth", "continuing-proof-merge-token"
        pins["merge-verifier-script-field-sha256"] = sha256(blob(merge_verifier)).digest()
    token = compile_lock(args.toolchain, out, "continuing-token-build", source, entry, pins)
    separator = asm("OP_CODESEPARATOR")

    def state(holder, units, *, frozen=False):
        return fixture_key(holder).verifying_key.to_string("compressed") + bytes([units | (0x80 if frozen else 0)])

    def token_output(holder, units, sats, *, frozen=False):
        return Output(sats, push(state(holder, units, frozen=frozen)) + separator + token)

    if args.dual_issuance:
        mint_locks = tuple(token_output(right["mint_holder"], right["units"], right["mint_sats"]).script
                           for right in profile["rights"])
        bootstrap, mints, cases = construct_dual_issuance(args.toolchain, out, profile, identity, mint_locks, regtest=regtest)
    else:
        mint_lock = token_output(profile["mint_holder"], profile["issued_units"], profile["previous_satoshis"]).script
        bootstrap, mint, cases = construct_issuance(args.toolchain, out, profile, identity, mint_lock, regtest=regtest)
    approved = Outpoint(bootstrap.txid_wire(), 0).text()
    report = {
        "schema": "4thgraph.spv-token.issued-proof-continuation/1", "scope": "isolated proof-required continuation test",
        "profile": profile, "profile_sha256": identity.hex(), "toolchain_revision": LINKER,
        "approved_anchor": approved, "public_fields": FIELDS, "circuit": dimensions, "parameters": params,
        "token_code_sha256": sha256(token).hexdigest(), "token_code_bytes": len(token),
        "verifier_sha256": sha256(verifier).hexdigest(), "verifier_bytes": len(verifier),
        "verifier_script_field_sha256": verifier_field_hash.hex(), "terminal_requires_proof_companion": True,
        "chain_inclusion": "not_run", "recursive_predecessor_proof": "not_run", "cases": cases,
    }
    if budget is not None:
        report["deployment_fee_budget"] = budget
    calculator = out / f"{CIRCUIT}_js/generate_witness.js"
    merge_calculator = out / f"merge/{MERGE_CIRCUIT}_js/generate_witness.js"

    def sign(key, preimage):
        return key.sign_digest_deterministic(hash256(preimage), hashfunc=sha256,
                                             sigencode=sigencode_der_canonize) + b"\x41"

    def build_spend(parent, holder, input_units, action, outputs, seed, *, frozen=False, signer=None, signed=True):
        previous = parent.outputs[0]
        require(previous == token_output(holder, input_units, previous.value, frozen=frozen),
                "incorrect current token state")
        funding = (regtest.fund_verifier(seed, verifier, verifier_sats) if regtest else
                   Transaction((Input(sha256(identity + bytes([seed])).digest(), 0),), (Output(verifier_sats, verifier),)))
        draft = Transaction((Input(parent.txid_wire(), 0), Input(funding.txid_wire(), 0)), tuple(outputs))
        prevouts = b"".join(i.outpoint() for i in draft.inputs)
        token_view = preimage_all(draft, 0, previous.value, token)
        proof_view = preimage_all(draft, 1, verifier_sats, suffix)
        authorization = sign(signer or fixture_key(holder), token_view) if signed else b""
        token_witness = b"".join(map(push, (authorization, identity, action,
                                           funding.serialize(), prevouts, token_view)))
        proof_witness_prefix = push(sign(sponsor, proof_view)) + push(proof_view)
        return draft, funding, prevouts, token_view, proof_view, token_witness, proof_witness_prefix

    def build_transfer(parent, holder, receiver, input_units, units, seed, *, frozen=False):
        change = input_units - units
        outputs = [token_output(receiver, units, parent.outputs[0].value - 100 - (1200 if change else 0))]
        if change:
            outputs.append(token_output(holder, change, 1200))
        return build_spend(parent, holder, input_units, state(receiver, units), outputs, seed, frozen=frozen)

    def build_management(parent, holder, units, seed, *, frozen, signer=manager, signed=True, next_units=None):
        output = token_output(holder, units if next_units is None else next_units,
                              parent.outputs[0].value - 100, frozen=not frozen)
        return build_spend(parent, holder, units, UNFREEZE if frozen else FREEZE, (output,), seed,
                           frozen=frozen, signer=signer, signed=signed)

    def burn_outputs(parent, holder, input_units, units, receipt_units):
        remaining = input_units - units
        previous_value = parent.outputs[0].value - 100
        if remaining:
            refund = token_output(holder, remaining, previous_value)
        else:
            refund = Output(previous_value, push(state(holder, 0)[:33]) + asm("OP_CHECKSIG"))
        record = BURN_DOMAIN.encode("ascii") + b"\0" + identity + bytes([receipt_units])
        return refund, Output(0, asm("OP_0 OP_RETURN") + push(record))

    def make_proof(name, view, prevouts, *, merging=False):
        witness_calculator, circuit, proving_key, verification_key, linked = (
            (merge_calculator, MERGE_CIRCUIT, merge_zkey, merge_vk, merge_linker) if merging else
            (calculator, CIRCUIT, zkey, vk, linker))
        public = [str(value) for value in limb_values(identity + hash256(view))]
        data = {**dict(zip(FIELDS, public, strict=True)), "preimage": list(view), "ordered_prevouts": list(prevouts)}
        witness, wtns = out / f"{name}.witness.json", out / f"{name}.wtns"
        proof, signals = out / f"{name}.proof.json", out / f"{name}.public.json"
        write(witness, data)
        start = perf_counter()
        command("node", witness_calculator, witness_calculator.parent / f"{circuit}.wasm", witness, wtns, cwd=out)
        command(args.snarkjs, "groth16", "prove", proving_key, wtns, proof, signals, cwd=out)
        elapsed = perf_counter() - start
        require(read(signals) == public, "independent preimage differs from circuit public values")
        require("OK!" in command(args.snarkjs, "groth16", "verify", verification_key, signals, proof, cwd=out),
                "independent Groth16 verifier rejected")
        packet, _ = script_operations(linked.verifier.witness(
            public_signals(signals.read_bytes()), proof.read_text(), sources=linked.inputs))
        return packet, checksum(proof), elapsed

    def replay(name, parent, material, height, packet, *, expected="accepted"):
        draft, funding, _, token_view, proof_view, token_witness, proof_witness_prefix = material
        verifier_witness = proof_witness_prefix + packet if packet else b""
        signed = draft.with_script(0, token_witness).with_script(1, verifier_witness)
        require(preimage_all(signed, 0, parent.outputs[0].value, token) == token_view
                and preimage_all(signed, 1, verifier_sats, suffix) == proof_view,
                "filling witnesses changed an executing view")
        parents = parent, funding
        heights = [height - 1, 3]
        if regtest:
            height, heights = regtest.context(parents)
        request = {"schema": "4thgraph.spend-request/1", "transaction_hex": signed.serialize().hex(),
                   "parents": [parent.serialize().hex(), funding.serialize().hex()], "spend_height": height,
                   "activation_height": 2, "utxo_heights": heights}
        result = validate_spend(request)
        write(out / f"{name}.input.json", request)
        write(out / f"{name}.script.json", result)
        require(result["status"] == expected and result["txid"] == signed.txid(), f"{name}: {result}")
        if regtest:
            if expected == "accepted":
                regtest.include(name, signed, parents, height=height)
            elif name in {"frozen-holder-transfer", "full-burn-wrong-record", "transfer-b-missing-proof",
                          "transfer-b-management-disallowed", "onward-payment-missing-proof"}:
                regtest.reject(name, signed)
        cases[name] = {"spend_request": f"{name}.input.json", "script": expected, "txid": signed.txid(),
                       "prevout": Outpoint(parent.txid_wire(), 0).text(),
                       "verifier_prevout": Outpoint(funding.txid_wire(), 0).text(),
                       "wire_sha256": sha256(signed.serialize()).hexdigest(), "wire_bytes": len(signed.serialize()),
                       "token_view_sha256d": hash256(token_view).hex(), "proof_view_sha256d": hash256(proof_view).hex(),
                       "successor_outpoints": [Outpoint(signed.txid_wire(), i).text() for i in range(len(signed.outputs))]}
        return signed

    def prove_spend(name, parent, material, height, *, expected="accepted"):
        packet, proof_sha, elapsed = make_proof(name, material[4], material[2])
        signed = replay(name, parent, material, height, packet, expected=expected)
        cases[name].update(proof_sha256=proof_sha, witness_and_prove_seconds=elapsed)
        return signed, packet

    def replay_lineage(path, right_vout=0):
        parent = bootstrap
        for index, name in enumerate(path):
            request = read(out / cases[name]["spend_request"])
            spend = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
            expected_vout = right_vout if index == 1 else 0
            require(request["parents"][0] == parent.serialize().hex() and spend.inputs[0].txid == parent.txid_wire()
                    and spend.inputs[0].vout == expected_vout, f"{name}: unexpected actual lineage input")
            require(validate_spend(request)["status"] == "accepted", f"{name}: receiver replay rejected")
            parent = spend

    def prove_merge(received, terminal_inputs):
        left, right = received
        recipient = manifest["coins"]["r1"]
        merge_change = manifest["coins"]["merge-change"]
        owners = tuple(right["recipient"] for right in profile["rights"])
        require(merge_change["holder"] == owners[0]
                and sum(r["units"] for r in terminal_inputs) == recipient["units"] + merge_change["units"],
                "merge change or supply differs from the approved fixture")
        funding = (regtest.fund_verifier(5, merge_verifier, VERIFIER_SATS) if regtest else
                   Transaction((Input(sha256(identity + b"\x05").digest(), 0),),
                               (Output(VERIFIER_SATS, merge_verifier),)))
        parents = left, right, funding
        inputs = tuple(Input(parent.txid_wire(), 0) for parent in parents)
        prevouts = b"".join(txin.outpoint() for txin in inputs)
        amount = left.outputs[0].value + right.outputs[0].value - MERGE_TOKEN_FEE - 1200
        outputs = (token_output(recipient["holder"], recipient["units"], amount),
                   token_output(owners[0], merge_change["units"], 1200))
        recipient_state = state(recipient["holder"], recipient["units"])
        height, heights = regtest.context(parents) if regtest else (11, [9, 10, 3])

        def assemble(final_outputs, *, wrong_holder=False, wrong_parent=False, omit_proof=False):
            tx = Transaction(inputs, final_outputs)
            proof_view = preimage_all(tx, 2, VERIFIER_SATS, suffix)
            for side, parent in enumerate(received):
                view = preimage_all(tx, side, parent.outputs[0].value, token)
                key = fixture_key(owners[0] if wrong_holder and side == 1 else owners[side])
                other = received[side if wrong_parent and side == 0 else 1 - side]
                witness = b"".join(map(push, (sign(key, view), identity, recipient_state, other.serialize(),
                                                bytes([side]), funding.serialize(), prevouts, view)))
                tx = tx.with_script(side, witness)
            if omit_proof:
                return tx, proof_view
            return tx.with_script(2, push(sign(sponsor, proof_view)) + push(proof_view)), proof_view

        def verify(name, tx, expected):
            raw = tx.serialize()
            request = {"schema": "4thgraph.spend-request/1", "transaction_hex": raw.hex(),
                       "parents": [p.serialize().hex() for p in parents], "spend_height": height,
                       "activation_height": 2, "utxo_heights": heights}
            result = validate_spend(request)
            write(out / f"{name}.input.json", request)
            write(out / f"{name}.script.json", result)
            require(result["status"] == expected and result["txid"] == tx.txid(), f"{name}: {result}")
            if regtest:
                if expected == "accepted":
                    regtest.include(name, tx, parents, height=height)
                else:
                    regtest.reject(name, tx)
            cases[name] = {"spend_request": f"{name}.input.json", "script": expected, "txid": tx.txid(),
                           "token_prevouts": [row["outpoint"] for row in terminal_inputs],
                           "verifier_prevout": Outpoint(funding.txid_wire(), 0).text(),
                           "wire_sha256": sha256(raw).hexdigest(), "wire_bytes": len(raw),
                           "successor_outpoints": [Outpoint(tx.txid_wire(), i).text() for i in range(len(tx.outputs))]}

        tx, proof_view = assemble(outputs)
        packet, proof_sha, elapsed = make_proof("merge", proof_view, prevouts, merging=True)
        broken, _ = assemble(outputs, wrong_holder=True)
        verify("merge-wrong-second-holder", broken.with_script(2, broken.inputs[2].script + packet), "rejected")
        broken, _ = assemble(outputs, wrong_parent=True)
        verify("merge-wrong-other-parent", broken.with_script(2, broken.inputs[2].script + packet), "rejected")
        broken, _ = assemble(outputs, omit_proof=True)
        verify("merge-missing-proof", broken, "rejected")
        redirected = outputs[0], token_output(owners[1], merge_change["units"], 1200)
        broken, broken_view = assemble(redirected)
        bad_packet, _, _ = make_proof("merge-redirected-change", broken_view, prevouts, merging=True)
        verify("merge-redirected-change", broken.with_script(2, broken.inputs[2].script + bad_packet), "rejected")
        merged = tx.with_script(2, tx.inputs[2].script + packet)
        verify("merge", merged, "accepted")
        cases["merge"].update(proof_sha256=proof_sha, witness_and_prove_seconds=elapsed,
                              proof_view_sha256d=hash256(proof_view).hex())

        terminal = []
        for vout, coin in enumerate((recipient, merge_change)):
            terminal.append({"outpoint": Outpoint(merged.txid_wire(), vout).text(), "units": coin["units"],
                             "owner": state(coin["holder"], coin["units"])[:33].hex()})
        if regtest:
            wallet_views["merge-recipient"] = regtest.wallet_view(merged, 0)
            wallet_views["merge-change"] = regtest.wallet_view(merged, 1)
            for name, parent in zip(("a", "b"), received, strict=True):
                wallet_views[f"merge-input-{name}-spent"] = regtest.wallet_view(parent, 0, spender=merged)
        return merged, {"inputs": terminal_inputs, "outputs": terminal, "height": height if regtest else None,
                        "verifier_script_field_sha256": pins["merge-verifier-script-field-sha256"].hex(),
                        "verifier_bytes": len(merge_verifier), "circuit": merge_dims, "parameters": merge_params}

    def prove_burn_pair(parent, holder, height, seed, *, input_units=18, partial_units=9):
        remaining = input_units - partial_units
        partial_outputs = burn_outputs(parent, holder, input_units, partial_units, partial_units)
        partial_material = build_spend(parent, holder, input_units, bytes([partial_units]), partial_outputs, seed)
        partial, _ = prove_spend("partial-burn", parent, partial_material, height)
        if regtest:
            wallet_views["partial-burn"] = regtest.wallet_view(partial, 1)
            wallet_views[f"{holder}-remainder"] = regtest.wallet_view(partial, 0)
        action = bytes([remaining])
        full_outputs = burn_outputs(partial, holder, remaining, remaining, remaining)
        full_material = build_spend(partial, holder, remaining, action, full_outputs, seed + 1)
        wrong_outputs = burn_outputs(partial, holder, remaining, remaining, remaining - 1)
        wrong_record = build_spend(partial, holder, remaining, action, wrong_outputs, seed + 1)
        prove_spend("full-burn-wrong-record", partial, wrong_record, height + 1, expected="rejected")
        cases["full-burn-wrong-record"]["rejected_input_index"] = 0
        full, _ = prove_spend("full-burn", partial, full_material, height + 1)
        replay("full-burn-missing-proof", partial, full_material, height + 1, b"", expected="rejected")
        require(partial.outputs == partial_outputs and full.outputs == full_outputs and full.outputs[0].value > 0,
                "accepted burn spend outputs differ from fixture")
        if regtest:
            wallet_views["full-burn"] = regtest.wallet_view(full, 1)
            wallet_views[f"{holder}-remainder-spent"] = regtest.wallet_view(partial, 0, spender=full)
            if args.full_lifecycle:
                wallet_views["r2-payment-spent"] = regtest.wallet_view(parent, 0, spender=partial)
        issued = profile["issued_units"]
        return {"issued_units": issued, "burned_units": input_units, "outstanding_units": issued - input_units,
                "partial": {"input_units": input_units, "burned_units": partial_units, "continuing_units": remaining,
                            "continuing_outpoint": Outpoint(partial.txid_wire(), 0).text(),
                            "record_outpoint": Outpoint(partial.txid_wire(), 1).text()},
                "full": {"input_units": remaining, "burned_units": remaining, "continuing_units": 0,
                         "refund_outpoint": Outpoint(full.txid_wire(), 0).text(),
                         "refund_satoshis": full.outputs[0].value,
                         "record_outpoint": Outpoint(full.txid_wire(), 1).text()}}

    def finish():
        if regtest:
            for name, view in wallet_views.items():
                write(out / f"{name}.view.json", view)
            report.update(chain_inclusion="isolated-regtest-confirmed", node=regtest.fixture.evidence,
                          node_rejections=regtest.rejections,
                          wallet_views={name: f"{name}.view.json" for name in wallet_views})
        write(out / "continuing-proof-report.json", report)
        write(out / "prover-manifest.json", build_manifest(out, report))
        if args.signed_funding:
            from demo70_deployment import export_deployment

            write(out / "deployment.operator.json", export_deployment(out, report, regtest.capital.serialize().hex()))

    if args.dual_issuance:
        splits = []
        for index, (right, minted) in enumerate(zip(profile["rights"], mints, strict=True)):
            holder = right["mint_holder"]
            material = build_transfer(minted, holder, holder, right["units"], right["split_units"], index + 1)
            split, _ = prove_spend(f'split-{right["id"]}', minted, material, 7 + index)
            splits.append(split)

        lineages, merge_inputs, change, received = {}, [], [], []
        for index, (right, split) in enumerate(zip(profile["rights"], splits, strict=True)):
            name, holder, units = right["id"], right["recipient"], right["split_units"]
            material = build_transfer(split, right["mint_holder"], holder, units, units, index + 3)
            if name == "b":
                replay("transfer-b-missing-proof", split, material, 9 + index, b"", expected="rejected")
                frozen = token_output(right["mint_holder"], units, split.outputs[0].value - 100, frozen=True)
                attempted_freeze = build_spend(split, right["mint_holder"], units, FREEZE, (frozen,), index + 3,
                                               signer=manager)
                prove_spend("transfer-b-management-disallowed", split, attempted_freeze, 9 + index, expected="rejected")
            receipt, _ = prove_spend(f"transfer-{name}", split, material, 9 + index)
            received.append(receipt)
            lineages[name] = ["genesis-right", f"authorized-mint-{name}", f"split-{name}", f"transfer-{name}"]
            replay_lineage(lineages[name], right_vout=index)
            merge_inputs.append({"outpoint": Outpoint(receipt.txid_wire(), 0).text(), "units": units,
                                 "owner": fixture_key(holder).verifying_key.to_string("compressed").hex()})
            change.append({"outpoint": Outpoint(split.txid_wire(), 1).text(), "units": right["change_units"],
                           "owner": fixture_key(right["mint_holder"]).verifying_key.to_string("compressed").hex()})
        if regtest:
            for right, split, receipt in zip(profile["rights"], splits, received, strict=True):
                wallet_views[f'transfer-{right["id"]}'] = regtest.wallet_view(receipt, 0)
                wallet_views[f'change-{right["id"]}'] = regtest.wallet_view(split, 1)
        terminal = merge_inputs + change
        require(sum(row["units"] for row in terminal) == profile["issued_units"], "dual issuance supply differs")
        require(len({row["outpoint"].split(":")[0] for row in merge_inputs}) == 2, "merge parents must be distinct")
        report.update(scope="dual issued 70-unit pre-merge fixture", lineages=lineages, merge_inputs=merge_inputs,
                      merge_status="requires-merge-enabled-policy",
                      terminal=terminal, change=change, ordered_transactions=["genesis-right", "authorized-mint-a",
                          "authorized-mint-b", "split-a", "split-b", "transfer-a", "transfer-b"])
        if args.include_merge:
            merged, merge = prove_merge(received, merge_inputs)
            terminal = merge["outputs"] + change
            require(sum(row["units"] for row in terminal) == profile["issued_units"], "merge changed issued supply")
            report.update(scope="dual issued 70-unit proof-required merge fixture", merge=merge, terminal=terminal,
                          merge_status="isolated-regtest-confirmed" if regtest else "script-verified")
            report["ordered_transactions"].append("merge")
        if args.full_lifecycle:
            r1, r2, retained = (manifest["coins"][name] for name in ("r1", "r2", "r1-change"))
            partial_units = manifest["coins"]["burn-9"]["units"]
            require(r1["units"] == r2["units"] + retained["units"] and r1["holder"] == retained["holder"]
                    and r2["units"] - partial_units == manifest["coins"]["burn-30"]["units"],
                    "onward and burn amounts differ from the lifecycle fixture")
            material = build_transfer(merged, r1["holder"], r2["holder"], r1["units"], r2["units"], 6)
            replay("onward-payment-missing-proof", merged, material, 12, b"", expected="rejected")
            onward, _ = prove_spend("onward-payment", merged, material, 12)

            def payment_coin(vout, coin):
                return {"outpoint": Outpoint(onward.txid_wire(), vout).text(), "units": coin["units"],
                        "owner": state(coin["holder"], coin["units"])[:33].hex()}

            payment = payment_coin(0, r2)
            retained_coin = payment_coin(1, retained)
            if regtest:
                wallet_views["r1-payment-spent"] = regtest.wallet_view(merged, 0, spender=onward)
                wallet_views["r2-payment"] = regtest.wallet_view(onward, 0)
            burn = prove_burn_pair(onward, r2["holder"], 13, 7, input_units=r2["units"], partial_units=partial_units)
            terminal = change + [merge["outputs"][1], retained_coin]
            require(sum(row["units"] for row in terminal) == burn["outstanding_units"] == 31,
                    "the four remaining Demo-70 outputs must total 31 units")
            if regtest:
                for name, parent in zip(("change-a", "change-b", "merge-change", "r1-change"),
                                        (*splits, merged, onward), strict=True):
                    wallet_views[f"final-{name}"] = regtest.wallet_view(parent, 1)
            report.update(scope="dual issued 70-unit proof-required lifecycle", burn=burn, terminal=terminal,
                          onward_payment={"input": merge["outputs"][0], "recipient": payment, "change": retained_coin})
            report["ordered_transactions"] += ["onward-payment", "partial-burn", "full-burn"]
        report["operator_operations"] = export_operator_operations(out, report)
        finish()
        return

    holder = profile["recipient"]
    first_material = build_transfer(mint, profile["mint_holder"], holder, 30, 18, 1)
    first, first_proof = prove_spend("first-payment", mint, first_material, 6)
    ordered = ["genesis-right", "authorized-mint", "first-payment"]
    terminal = [{"outpoint": Outpoint(first.txid_wire(), 1).text(), "units": 12}]

    burn = None
    if args.burn_lifecycle:
        burn = prove_burn_pair(first, holder, 7, 2)
        ordered += ["partial-burn", "full-burn"]
    elif args.management_lifecycle:
        if regtest:
            wallet_views["carol-received"] = regtest.wallet_view(first, 0)
        freeze_material = build_management(first, holder, 18, 2, frozen=False)
        frozen, freeze_proof = prove_spend("freeze-carol", first, freeze_material, 7)
        if regtest:
            wallet_views["carol-frozen"] = regtest.wallet_view(frozen, 0)
        wrong_manager = build_management(first, holder, 18, 2, frozen=False, signer=fixture_key(holder))
        missing_manager = build_management(first, holder, 18, 2, frozen=False, signed=False)
        replay("freeze-wrong-manager", first, wrong_manager, 7, freeze_proof, expected="rejected")
        replay("freeze-missing-manager", first, missing_manager, 7, freeze_proof, expected="rejected")
        changed_units = build_management(first, holder, 18, 2, frozen=False, next_units=17)
        prove_spend("freeze-changed-units", first, changed_units, 7, expected="rejected")

        frozen_spend = build_transfer(frozen, holder, "dave", 18, 18, 3, frozen=True)
        prove_spend("frozen-holder-transfer", frozen, frozen_spend, 8, expected="rejected")
        frozen_burn = build_spend(frozen, holder, 18, b"\x12", burn_outputs(frozen, holder, 18, 18, 18), 3,
                                  frozen=True)
        prove_spend("frozen-holder-burn", frozen, frozen_burn, 8, expected="rejected")
        unfreeze_material = build_management(frozen, holder, 18, 3, frozen=True)
        restored, _ = prove_spend("unfreeze-carol", frozen, unfreeze_material, 8)
        replay("unfreeze-missing-proof", frozen, unfreeze_material, 8, b"", expected="rejected")
        replay("unfreeze-stale-proof", frozen, unfreeze_material, 8, freeze_proof, expected="rejected")
        recovered_spend = build_transfer(restored, holder, "dave", 18, 18, 4)
        if regtest:
            wallet_views["carol-restored"] = regtest.wallet_view(restored, 0)
        onward, _ = prove_spend("restored-holder-transfer", restored, recovered_spend, 9)
        if regtest:
            wallet_views["carol-restored-spent"] = regtest.wallet_view(restored, 0, spender=onward)
            wallet_views["dave-payment"] = regtest.wallet_view(onward, 0)

        ordered += ["freeze-carol", "unfreeze-carol", "restored-holder-transfer"]
        management = {"manager_key": manager_key.hex(), "units": 18,
                      "owner": fixture_key(holder).verifying_key.to_string("compressed").hex(),
                      "received_outpoint": Outpoint(first.txid_wire(), 0).text(),
                      "frozen_outpoint": Outpoint(frozen.txid_wire(), 0).text(),
                      "restored_outpoint": Outpoint(restored.txid_wire(), 0).text(),
                      "onward_outpoint": Outpoint(onward.txid_wire(), 0).text()}
        if args.include_burns:
            burn = prove_burn_pair(onward, "dave", 10, 5)
            ordered += ["partial-burn", "full-burn"]
            if regtest:
                wallet_views["alice-retained"] = regtest.wallet_view(first, 1)
        else:
            terminal.insert(0, {"outpoint": management["onward_outpoint"], "units": 18})
    else:
        second_material = build_transfer(first, holder, "dave", 18, 18, 2)
        second, _ = prove_spend("second-payment", first, second_material, 7)
        replay("second-missing-proof", first, second_material, 7, b"", expected="rejected")
        replay("second-mismatched-proof", first, second_material, 7, first_proof, expected="rejected")
        require("Invalid proof" in command(args.snarkjs, "groth16", "verify", vk, out / "second-payment.public.json",
                                           out / "first-payment.proof.json", cwd=out, expected=1),
                "unexpected mismatch verdict")
        ordered.append("second-payment")
        require(second.outputs == (token_output("dave", 18, 1600),), "terminal recipient state differs")
        terminal.insert(0, {"outpoint": Outpoint(second.txid_wire(), 0).text(), "units": 18})

    replay_lineage(ordered)
    report.update(lineage_replay=ordered, terminal=terminal)
    if args.burn_lifecycle:
        report["scope"] = "isolated same-policy partial and full burn test"
    if burn is not None:
        report["burn"] = burn
    if args.management_lifecycle:
        scope = "isolated managed issuance through partial and full burn" if burn else (
            "isolated same-policy freeze, unfreeze and holder re-spend test")
        report.update(scope=scope, management=management,
                      operator_operations=export_operator_operations(out, report))
    finish()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("output", "toolchain", "circom", "snarkjs", "ptau"):
        parser.add_argument("--" + name, type=lambda p: Path(p).resolve(), required=True)
    parser.add_argument("--ptau-sha256", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--burn-lifecycle", action="store_true", help="exercise partial and full burn under one proof policy")
    mode.add_argument("--management-lifecycle", action="store_true", help="exercise manager and holder transitions")
    mode.add_argument("--dual-issuance", action="store_true", help="exercise both issuance rights and transfer both merge parents")
    parser.add_argument("--include-merge", action="store_true", help="settle a merge of the two independently issued parents")
    parser.add_argument("--full-lifecycle", action="store_true", help="continue the dual issuance merge through payment and both burns")
    parser.add_argument("--include-burns", action="store_true", help="burn the managed recipient's coin in two steps")
    parser.add_argument("--regtest", action="store_true", help="fund and mine the management fixture on an isolated regtest")
    parser.add_argument("--signed-funding", action="store_true", help="use P2PKH funding in the managed regtest policy")
    parser.add_argument("--fee-budget", type=Path, help="pin an explicit satoshi budget for the signed funding fixture")
    args = parser.parse_args()
    try:
        require(not args.regtest or args.management_lifecycle or args.dual_issuance,
                "regtest requires --management-lifecycle or --dual-issuance")
        require(not args.include_burns or args.management_lifecycle, "include-burns requires --management-lifecycle")
        require(not args.include_merge or args.dual_issuance, "include-merge requires --dual-issuance")
        require(not args.full_lifecycle or args.include_merge, "full-lifecycle requires --include-merge")
        require(not args.signed_funding or (args.management_lifecycle and args.regtest),
                "signed-funding requires --management-lifecycle and --regtest")
        require(args.fee_budget is None or args.signed_funding, "fee-budget requires --signed-funding")
        require(command("git", "rev-parse", "HEAD", cwd=args.toolchain).strip() == LINKER
                and not command("git", "status", "--porcelain", cwd=args.toolchain).strip(),
                "use the clean pinned #240 linker checkout")
        sys.path[:0] = [str(args.toolchain / "src"), str(ACCEPTANCE)]
        if args.regtest:
            sys.path[:0] = list(map(str, (ROOT, PROJECT / "reference", PROJECT / "recursion", ROOT / "projects/groth16/reference")))
        run(args)
    except (KeyError, OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"continuation test failed: {error}\n")
    print(args.output / "continuing-proof-report.json")


if __name__ == "__main__":
    main()
