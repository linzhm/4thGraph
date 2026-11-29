"""Check self-reproducing one-token layouts, or prove and mine with matching parameters."""

import argparse
from dataclasses import replace
from hashlib import file_digest, sha256
import json
import lzma
from pathlib import Path
import sys
from time import perf_counter

from closed_single_circuit import MODE, source, witness
from covenant_backtrace import PROOF_FIELDS
from flexible_parent_probe import check_rows
from fourthgraph_verifier import AFFINE_RELEASES, LAYOUTS, Verifier, load_checkout, proof_packets
from parent_prefix import sha256_continue
from payment_cost import measure_bundle
import prepared_closed_single as baseline
import prepared_shared_template as shared_template
from regtest_support import Regtest, one_input, p2pk, save, test_signer
from route_d_batch import token_output, token_state
from shared.evaluate import ScriptError, evaluate
from shared.script import asm, decode_num, push
from shared.transaction import Input, Output, Transaction, hash256, preimage_all
from snarkjs_adapter import load_artifacts, load_verification_key
from split_witness import SplitLayout
from spv_payment import RegtestHeaderChain
from spv_regtest import archive_packet, header_chain, included_packet, read_packet
from statement import public_inputs
from transfer import COMPACT_SCRIPTCODE
from witness_file import write_witness


def layout(path):
    import wgpu
    adapter = wgpu.gpu.request_adapter_sync(power_preference="high-performance")
    if adapter.info["backend_type"] != "Metal" or adapter.info["adapter_type"] == "CPU":
        raise RuntimeError("hardware Metal required")
    return SplitLayout(path / "closed_single.sym", adapter.request_device_sync()), adapter.info["device"]


def check_script(profile, policy, opening, payment, verifier, *, source_funding=None, outputs=None):
    """Run the emitted settlement relation to the point where it calls Groth16."""
    tx = payment if outputs is None else replace(payment, outputs=outputs)
    shared = profile is not baseline
    backend = policy.backend if shared else None
    units, owner = token_state(tx.outputs[int(shared)], policy.digest)
    proof_fields = [bytes(48)] * PROOF_FIELDS
    if backend is not None:
        proof_fields = [bytes(size) for size in proof_packets(backend.layout)]
        if policy.proof_padding is not None:
            proof_fields.append(policy.proof_padding)
    proof_slots = len(proof_fields)
    if shared:
        disclosed = bytes(shared_template.COMPANION_BYTES) if source_funding is None else source_funding.serialize()
        proof_fields += [disclosed, opening.meta]
    else:
        proof_fields = [policy.program] + proof_fields + [opening.claim]
    fields = proof_fields + [
        units.to_bytes(8, "little") + owner, opening.units.to_bytes(8, "little"),
        policy.digest, b"".join(item.outpoint() for item in tx.inputs),
        preimage_all(tx, 1, verifier.outputs[0].value, COMPACT_SCRIPTCODE),
    ]
    relation = policy.relation() if shared else baseline.settlement_relation(policy.root)
    stack, alt = evaluate(relation, fields)
    if backend is not None:
        expected = proof_slots - int(policy.proof_padding is not None) + 1
        if len(alt) != 1 or len(stack) != expected or len(stack[-1]) != 32:
            raise AssertionError("unexpected packed verifier stack")
        return tuple(int.from_bytes(stack[-1][offset:offset+16], "little") for offset in (0, 16))
    if len(alt) != 1 or len(stack) != PROOF_FIELDS + 2:
        raise AssertionError("unexpected verifier stack")
    return tuple(map(decode_num, stack[-2:]))


def shared_template_rejections(node, policy, payment, parents, prior_companion, other_verifier,
                               sign, proof, opening, other_opening):
    """Revalidate the relevant input against actual confirmed outputs and new preimages."""
    companion, verifier, parent = parents
    proof_wire = policy.proof_wire(proof, opening)
    actual = {tx.txid_wire(): tx for tx in (*parents, other_verifier)}
    records = {record["txid"]: record for record in node.evidence["transactions"].values()}
    height = records[payment.txid()]["height"]
    block = node.node.call("getblockhash", height - 1)

    def seal(verifier_point, token_point, metadata, disclosed=verifier, holder_parent=parent,
             source=prior_companion):
        tx = replace(payment, inputs=(payment.inputs[0], verifier_point, token_point), outputs=(
            shared_template.receipt_out(verifier_point.outpoint() + token_point.outpoint(), metadata.meta),
            payment.outputs[1],
        ))
        return policy.with_proof_wire(tx, companion, disclosed, holder_parent, sign, proof_wire, metadata,
                                      source=source)

    _, verifier_point, token_point = payment.inputs
    alternate = Input(other_verifier.txid_wire(), 0)
    if (other_verifier.outputs != verifier.outputs or alternate.outpoint() == verifier_point.outpoint()
            or other_opening.meta[1:33] == opening.meta[1:33]):
        raise ValueError("negative cases require distinct, real openings")
    # Use the holder's original token script only to fill the fixed-width vin 2.
    # The queried verifier still sees the actual prevouts including receipt vout 0.
    filler = replace(parent, outputs=(parent.outputs[1],))
    wrong_vout = seal(verifier_point, Input(parent.txid_wire(), 0), opening, holder_parent=filler)
    cases = (
        ("node-shared-template-original", payment, (0, 1, 2), ("ok", "ok", "ok")),
        ("node-other-verifier-valid-funding", seal(alternate, token_point, opening, disclosed=other_verifier),
         (0, 1), ("ok", "ok")),
        ("node-other-verifier-stale-funding", seal(alternate, token_point, opening),
         (0, 1), ("error", "ok")),
        ("node-other-real-parent-midstate", seal(verifier_point, token_point,
                                                 replace(opening, meta=other_opening.meta)),
         (0, 1), ("error", "error")),
        ("node-other-real-parent-opening", seal(verifier_point, token_point, other_opening, source=companion),
         (0, 1), ("ok", "error")),
        ("node-wrong-parent-vout", wrong_vout, (0, 1), ("ok", "error")),
    )
    results = {}
    for label, candidate, vins, expected in cases:
        raw = candidate.serialize().hex()
        queries = []
        for vin in vins:
            txin = candidate.inputs[vin]
            funding = actual[txin.txid]
            output = funding.outputs[txin.vout]
            queries.append(dict(tx=raw, n=vin, reportflags=True, prevblockhash=block, txo={
                "lock": output.script.hex(), "value": output.value, "height": records[funding.txid()]["height"],
            }))
        result = node.node.call("verifyscript", queries, False, 20_000)
        if tuple(row["result"] for row in result) != expected:
            raise AssertionError(f"{label} produced unexpected Script results: {result}")
        results[label] = {"txid": candidate.txid(), "vins": vins, "results": result}
    return results


def circuit_profile(shared, verifier_layout):
    if verifier_layout:
        return shared_template.circuit_layout(shared_template.packed_proof_bytes(verifier_layout))
    return shared_template if shared else baseline


def run(args, device, key, *, node=None, transform=None):
    shared = args.shared_template
    profile = circuit_profile(shared, args.verifier_layout)
    token_vout = int(shared)
    owners = tuple(test_signer(41 + i) for i in range(args.payments + 1))
    issuer = test_signer(45)
    sponsors = tuple(test_signer(46 + i) for i in range(args.payments))
    if node is None:
        capital = Transaction((Input(b"c" * 32, 0),), (Output(100_000_000, asm("OP_1")),) * 2)
        include = lambda label, tx, parents: tx
    else:
        if (node.node.call("getblockchaininfo")["chain"] != "regtest"
                or node.node.call("getconnectioncount") or node.node.call("getblockcount")):
            raise ValueError("requires a fresh isolated regtest")
        capital = node.setup(outputs=2, anchor_tag=profile.DOMAIN)
        include = node.include
    root = include("issuer", Transaction((Input(capital.txid_wire(), 0),),
                                        (Output(20_000, p2pk(issuer[0])),)), (capital,))
    backend = Verifier(args.fourthgraph, args.verifier_layout, key) if args.verifier_layout else None
    policy_class = shared_template.Policy if shared else baseline.Policy
    options = {"backend": backend, "template_codec": args.template_codec} if shared else {}
    policy = policy_class(root.txid_wire(), key, optimized=shared or args.optimized, **options)
    parent = include("mint", one_input(root, 0, token_output(policy.digest, 300, owners[0][0]), issuer[1]), (root,))
    funding = include("sponsor", Transaction((Input(capital.txid_wire(), 1),),
                  tuple(Output(700_000, p2pk(owner)) for owner, _ in sponsors for _ in range(2))), (capital,))
    mining = node is not None
    previous_companion = None
    first_verifier = None
    rows, packets, failures = [], {}, {}
    constraint_file = args.build / "closed_single.r1cs"
    filler_width = push(bytes(48)) * PROOF_FIELDS
    if backend is not None:
        filler_width = b"".join(push(bytes(size)) for size in proof_packets(backend.layout))
        if policy.proof_padding is not None:
            filler_width += push(policy.proof_padding)
    for i, (holder, recipient, sponsor) in enumerate(zip(owners[:-1], owners[1:], sponsors, strict=True), 1):
        companion, verifier = (include(f"{i}-{name}", one_input(funding, index, Output(600_000, lock),
                              sponsor[1]), (funding,)) for index, (name, lock) in enumerate(
                              (("companion", policy.companion), ("verifier", policy.verifier)), (i-1)*2))
        opening = policy.opening(parent, previous_companion)
        statement = policy.statement(opening)
        parent_vout = 0 if i == 1 else token_vout
        draft = policy.draft(companion, verifier, ((parent, parent_vout),), ((300, recipient[0]),),
                            **({"opening": opening} if shared else {}))
        funding_arg = {"source": previous_companion} if shared else {}
        if statement[len(profile.DOMAIN)+64:len(profile.DOMAIN)+100] != draft.inputs[2].outpoint():
            raise AssertionError("the statement does not open the real token operand")
        start = perf_counter()
        values = witness(device, statement, opening.private, profile)
        path = args.out / f"{i}.wtns"
        write_witness(path, values)
        witness_seconds = perf_counter() - start
        constraints = check_rows(constraint_file, values)
        del values
        if mining:
            from python_prover import prove

            print(f"Payment {i}: proving {opening.point.hex()}", file=sys.stderr, flush=True)
            artifact = prove(args.zkey, path, transform, verified_zkey_sha256=args.verified_zkey_sha256)
            proof_key, signals, proof = load_artifacts(artifact["key"], artifact["proof"], artifact["public_signals"])
            if proof_key != key or tuple(signals) != public_inputs(statement):
                raise ValueError("proof does not match the actual transaction declaration")
            save(args.out / f"{i}-proof.json", artifact)
            payment = policy.witness(draft, companion, verifier, parent, holder[1], proof, opening, **funding_arg)
            proof_seconds = artifact["timings"]["prove_seconds"]
            print(f"Payment {i}: proof verified in Python, {proof_seconds:.2f} s to produce",
                  file=sys.stderr, flush=True)
        else:
            payment = policy.with_proof_wire(draft, companion, verifier, parent, holder[1], filler_width, opening,
                                             **funding_arg)
            proof_seconds = None
        path.unlink()
        if check_script(profile, policy, opening, payment, verifier, source_funding=previous_companion) != public_inputs(statement):
            raise AssertionError("Script and circuit disagree on the transaction statement")
        if i == 1:
            # Keep the mint's legitimate output while replacing the actual issuance root.
            false_mint = replace(parent, inputs=(replace(parent.inputs[0], txid=bytes(32)),))
            wrong = policy.opening(false_mint)
            assert_bad_witness(device, constraint_file, policy.statement(wrong), wrong.private,
                               failures, "foreign-mint-root", profile)
        if i == 2:
            try:
                check_script(profile, policy, opening, payment, verifier, source_funding=previous_companion,
                             outputs=(*payment.outputs, payment.outputs[token_vout]))
            except ScriptError as failure:
                failures["extra-output"] = str(failure)
            else:
                raise AssertionError("an extra token output passed")
            # Mutations are checked after regenerating the full witness and public digest.
            mutations = [("parent-txid", 64, 1), ("parent-vout", 96, 1), ("quantity", 100, 1),
                         ("prefix-state", MODE + 1, 1), ("processed-length", MODE + 33, 64)]
            mutations.append(("companion-vout", MODE + 69, 1) if shared
                             else ("companion-outpoint", MODE + 37, 1))
            for label, offset, mask in mutations:
                altered = bytearray(statement)
                altered[len(profile.DOMAIN) + offset] ^= mask
                assert_bad_witness(device, constraint_file, bytes(altered), opening.private, failures, label, profile)
            if shared:
                wrong_source = replace(previous_companion, locktime=previous_companion.locktime + 1)
                try:
                    check_script(profile, policy, opening, payment, verifier, source_funding=wrong_source)
                except ScriptError as failure:
                    failures["companion-outpoint"] = str(failure)
                else:
                    raise AssertionError("Script accepted unrelated parent companion funding")
        if mining:
            if i == 2:
                failures["node-wrong-holder"] = node.reject(
                    policy.witness(draft, companion, verifier, parent, sponsor[1], proof, opening, **funding_arg))
                inflated = replace(draft, outputs=(*draft.outputs[:token_vout],
                                                   token_output(policy.digest, 301, recipient[0])))
                failures["node-inflation"] = node.reject(
                    policy.witness(inflated, companion, verifier, parent, holder[1], proof, opening, **funding_arg))
                extra = replace(draft, outputs=(*draft.outputs, draft.outputs[token_vout]))
                failures["node-extra-output"] = node.reject(
                    policy.witness(extra, companion, verifier, parent, holder[1], proof, opening,
                                   declared_output=draft.outputs[token_vout], **funding_arg))
            include(f"{i}-payment", payment, (companion, verifier, parent))
            node.node.call("generatetoaddress", 1, node.address)
            chain = header_chain(node.node)
            packet = included_packet(node, f"{i}-payment", payment)
            parent_label = "mint" if i == 1 else f"{i-1}-payment"
            direct = (included_packet(node, f"{i}-companion", companion),
                      included_packet(node, f"{i}-verifier", verifier),
                      included_packet(node, parent_label, parent))
            receipt = policy.receive(chain, packet, direct, payment.txid_wire(), token_vout, 300, recipient[0])
            if receipt.outpoint != Input(payment.txid_wire(), token_vout).outpoint():
                raise AssertionError("different confirmed recipient outpoint")
            packets[str(i)] = [archive_packet(p) for p in (packet, *direct)]
            print(f"Payment {i}: confirmed {payment.txid()} and independently verified receipt",
                  file=sys.stderr, flush=True)
        next_opening = policy.opening(payment, companion)
        private_width = profile.SUFFIX_BYTES + (0 if shared else len(companion.serialize()))
        if len(next_opening.private) != private_width:
            raise AssertionError("the payment cannot be opened by the same circuit")
        boundary = int.from_bytes(next_opening.meta[33:37], "little")
        commitment = sha256_continue(next_opening.meta[1:33], boundary, next_opening.private[:profile.SUFFIX_BYTES])
        if sha256(commitment).digest() != payment.txid_wire():
            raise AssertionError("SHA-256 checkpoint does not open the final txid")
        if shared and mining and i == 2:
            failures.update(shared_template_rejections(node, policy, payment, (companion, verifier, parent),
                                                       previous_companion, first_verifier, holder[1], proof,
                                                       opening, next_opening))
        rows.append({"generation": i, "txid": payment.txid(), "input_outpoint_wire": opening.point.hex(),
                     "bundle": measure_bundle(companion=(companion,), verifier=(verifier,), settlement=(payment,)),
                     "parent_private_bytes": len(opening.private), "parent_claim_bytes": len(opening.claim),
                     "public_statement": statement.hex(), "r1cs_checked_rows": constraints,
                     "recipient": recipient[0].hex(), "units": opening.units,
                     "witness_with_write_seconds": witness_seconds, "prove_seconds": proof_seconds,
                     "node_timings": node.confirmation_timings[f"{i}-payment"] if mining else None,
                     "checkpoint_processed_bytes": boundary})
        if backend is not None:
            proof_width = shared_template.packed_proof_bytes(backend.layout)
            rows[-1].update(proof_witness_bytes=proof_width,
                            binding_unlocking_bytes=sum(len(vin.script) for vin in payment.inputs) - proof_width,
                            verifier_lock_bytes=len(policy.verifier))
        if mining:
            parent = receipt.transaction
        else:
            parent = payment
        previous_companion = companion
        if i == 1:
            first_verifier = verifier
    totals = [row["bundle"]["total"]["bytes"] for row in rows]
    if len(set(totals)) != 1:
        raise AssertionError(f"settlement bytes grow between generations: {totals}")
    if mining:
        headers = header_chain(node.node).headers
        with lzma.open(args.out / "packets.json.xz", "xt") as archive:
            json.dump({"headers": [item.hex() for item in headers], "payments": packets}, archive)
        pins = {"issuance_root": root.txid(), "policy": policy.digest.hex(), "tip": hash256(headers[-1])[::-1].hex(),
                "key": artifact["key"], "optimized": policy.optimized, "payment_count": args.payments}
        if shared:
            pins.update(shared_template=True, token_vout=token_vout)
            pins["template_codec"] = args.template_codec
        if backend is not None:
            pins["verifier_layout"] = backend.layout
        save(args.out / "recipient.json", pins)
    return {"scope": "Groth16 regtest" if mining else "signed size control, placeholder proof, no mining",
            "payments": rows, "rejections": failures, "checkpoint_program_bytes": len(policy.program),
            "constraints": constraints, "required_power": (constraints + 2).bit_length(),
            "optimized": policy.optimized,
            "shared_template": shared,
            "template_codec": args.template_codec,
            "verifier_layout": args.verifier_layout,
            "verifier_revision": backend.revision if backend is not None else None,
            "verification_key_profile": "Matching zkey" if mining else "Archived prepared-closed-pair VK for script sizing only",
            "zero_history_growth": totals[1] - totals[0], "node_evidence": node.evidence if mining else None}


def assert_bad_witness(device, constraint_file, statement, private, failures, label, profile):
    values = witness(device, statement, private, profile)
    try:
        check_rows(constraint_file, values)
    except ValueError as failure:
        if not str(failure).startswith("unsatisfied R1CS row "):
            raise
        failures[label] = str(failure)
    else:
        raise AssertionError(f"the circuit accepted {label}")


def replay(directory, pins, *, fourthgraph=None):
    profile = shared_template if pins.get("shared_template") else baseline
    key = load_verification_key(pins["key"])
    verifier_layout = pins.get("verifier_layout")
    if verifier_layout and fourthgraph is None:
        raise ValueError("the pinned policy requires a 4thGraph checkout")
    backend = Verifier(fourthgraph, verifier_layout, key) if verifier_layout else None
    options = {}
    if profile is shared_template:
        old_codec = "compact" if pins.get("compact_template") else "legacy"
        options = {"backend": backend, "template_codec": pins.get("template_codec", old_codec)}
    policy = profile.Policy(bytes.fromhex(pins["issuance_root"])[::-1], key, optimized=pins.get("optimized", False),
                            **options)
    if policy.digest.hex() != pins["policy"]:
        raise ValueError("wrong pinned policy")
    report = json.loads((directory / "summary.json").read_text())
    with lzma.open(directory / "packets.json.xz", "rt") as stream:
        archive = json.load(stream)
    chain = RegtestHeaderChain(tuple(map(bytes.fromhex, archive["headers"])))
    if hash256(chain.headers[-1])[::-1].hex() != pins["tip"]:
        raise ValueError("wrong adopted chain tip")
    previous = None
    totals = []
    for row in report["payments"]:
        packet, *parents = [read_packet(chain, value) for value in archive["payments"][str(row["generation"])]]
        receipt = policy.receive(chain, packet, parents, bytes.fromhex(row["txid"])[::-1],
                                 pins.get("token_vout", 0), row["units"], bytes.fromhex(row["recipient"]))
        actual = receipt.transaction.inputs[2].outpoint()
        if actual.hex() != row["input_outpoint_wire"] or (previous is not None and actual != previous):
            raise ValueError("the successive transfer spends a different token")
        transactions = {tx.txid_wire(): tx for tx, _ in (packet.open(chain) for packet in parents)}
        guard, verifier = (transactions[i.txid] for i in receipt.transaction.inputs[:2])
        bundle = measure_bundle(companion=(guard,), verifier=(verifier,), settlement=(receipt.transaction,))
        if bundle != row["bundle"]:
            raise ValueError("bundle bytes differ from the confirmed payment")
        totals.append(bundle["total"]["bytes"])
        previous = receipt.outpoint
    if len(totals) != pins.get("payment_count", 3) or len(totals) < 2 or len(set(totals)) != 1:
        raise ValueError("expected consecutive equal-width payment bundles")
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "out", "zkey", "ntt-shader", "cookie"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--node-url")
    parser.add_argument("--verified-zkey-sha256", help="fingerprint from independently verified phase-2 parameters")
    parser.add_argument("--emit", action="store_true")
    parser.add_argument("--optimized", action="store_true", help="use compact verifier arithmetic and shared fragments")
    parser.add_argument("--shared-template", action="store_true", help="share one template across the guard checks")
    codecs = parser.add_mutually_exclusive_group()
    codecs.add_argument("--template-codec", choices=shared_template.TEMPLATE_CODECS, default="legacy")
    codecs.add_argument("--compact-template", dest="template_codec", action="store_const", const="compact",
                        help="use the cost-based shared template encoder")
    parser.add_argument("--fourthgraph", type=Path, help="pinned 4thGraph checkout")
    parser.add_argument("--verifier-layout", choices=LAYOUTS)
    parser.add_argument("--payments", type=int, choices=(2, 3), default=3)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--pins", type=Path)
    args = parser.parse_args()
    if args.verifier_layout and (not args.shared_template or not args.fourthgraph):
        parser.error("4thGraph verifier layouts require --shared-template and --fourthgraph")
    if args.template_codec != "legacy" and not args.shared_template:
        parser.error("a template codec requires --shared-template")
    if args.fourthgraph:
        args.fourthgraph = load_checkout(args.fourthgraph)
    if args.emit:
        print(source(circuit_profile(args.shared_template, args.verifier_layout)), end="")
        return
    if args.replay:
        if args.out is None or args.pins is None:
            parser.error("replay requires the archive directory and separately pinned recipient configuration")
        print(replay(args.out, json.loads(args.pins.read_text()), fourthgraph=args.fourthgraph))
        return
    if args.build is None or args.out is None:
        parser.error("provide --build and a new --out directory")
    group = (args.zkey, args.ntt_shader, args.cookie, args.node_url)
    if any(group) and not all(group):
        parser.error("mining requires the matching zkey, shader, node URL and cookie")
    if args.verified_zkey_sha256 is not None:
        if args.zkey is None:
            parser.error("--verified-zkey-sha256 requires --zkey")
        with args.zkey.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != args.verified_zkey_sha256:
                parser.error("proving key differs from the verified ceremony artifact")
    if args.zkey:
        from python_prover import MetalNtt, ZKey

        with args.zkey.open("rb") as stream:
            proving_key = ZKey.read(stream)
        if args.verifier_layout in AFFINE_RELEASES and proving_key.size < (1 << 24):
            version, _ = AFFINE_RELEASES[args.verifier_layout]
            parser.error(f"the {version} affine parent-opening circuit requires a 2^24 proving domain")
        key = load_verification_key(proving_key.verification_key())
    args.out.mkdir()
    device, name = layout(args.build)
    if args.zkey:
        result = run(args, device, key, node=Regtest(args.node_url, args.cookie), transform=MetalNtt(args.ntt_shader))
    else:
        fixture = Path(__file__).resolve().parents[1] / "fixtures/route-d-a-closed-settlement/alice-to-bob-proof.json"
        result = run(args, device, load_verification_key(json.loads(fixture.read_text())))
    with (args.build / "closed_single.r1cs").open("rb") as stream:
        result["r1cs_sha256"] = file_digest(stream, "sha256").hexdigest()
    result["device"] = name
    save(args.out / "summary.json", result)


if __name__ == "__main__":
    main()
