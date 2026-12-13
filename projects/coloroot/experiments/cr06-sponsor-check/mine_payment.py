"""Mine matched CR06 and CR07 payments with genuine test Groth16 proofs."""

import argparse
from dataclasses import replace
from hashlib import new, sha256
import json
import os
from pathlib import Path

from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.script import asm, push, script_operations
from projects.coloroot.protocol.spend import UTXO, build_spend
from fourthgraph.bsv.transaction import Output, blob

from managed_fresh_controls import SIGHASH, load_proof_build
from managed_shared_controls import SharedFixture
from measure import CandidateFixture
from regtest import RegtestDemo


def compact_parent(transaction, raw_parent):
    from parent_reconstruction import encode_opening

    original = transaction.inputs[0].script
    pushes = tuple(script_operations(original))
    if len(pushes) != 8 or pushes[3] != push(raw_parent):
        raise ValueError("the holder witness does not push the exact approved verifier parent")
    script = b"".join((*pushes[:3], encode_opening(raw_parent), *pushes[4:]))
    if evaluate(script) != evaluate(original):
        raise ValueError("parent reconstruction changed the actual witness stack")
    return transaction.with_script(0, script)


def mine_payment(demo, fixture, *, compact_opening=False):
    def fund(satoshis, lock):
        return UTXO(demo.fund((Output(satoshis, lock),))[0], 0)

    issuer_key = fixture.keys.public["alice"]
    issuer_lock = p2pkh_lock(new("ripemd160", sha256(issuer_key).digest()).digest())
    anchor = fund(10_000, issuer_lock)
    sponsor = fund(370_000, fixture.sponsor_lock)
    fixture.identity = fixture.make_identity(
        anchor.outpoint.txid + anchor.vout.to_bytes(4, "little"),
        fixture.proof_build.policy_digest, fixture.proof_build.verifier_field_hash, fixture.keys.public["operator"],
    )
    draft = build_spend((anchor, sponsor), (fixture.coin(10_000, "alice"), Output(320_000, fixture.sponsor_lock)))
    issuer_sig = fixture.signature(draft, 0, anchor, "alice", issuer_lock)
    issue = draft.with_script(0, push(issuer_sig + bytes((SIGHASH,))) + push(issuer_key))
    issue = issue.with_script(1, fixture.fee_witness(draft, 1, sponsor))
    issuance_replay = fixture.check(issue, (anchor, sponsor), (True, True))
    issuance = demo.mine(issue)

    source = fund(500_000, fixture.sponsor_lock)
    draft = build_spend((source,), (Output(0, fixture.verifier_lock), Output(180_000, fixture.sponsor_lock)))
    preparation = draft.with_script(0, fixture.fee_witness(draft, 0, source))
    preparation_replay = fixture.check(preparation, (source,), (True,))
    funded_verifier = demo.mine(preparation)

    sponsor = fund(370_000, fixture.sponsor_lock)
    previous = UTXO(issue, 0), sponsor, UTXO(preparation, 0)
    draft = build_spend(previous, (fixture.coin(10_000, "bob"), Output(49_000, fixture.sponsor_lock)))
    payment = fixture.assemble("payment", draft, previous, ("alice",))
    actual = demo.parents(payment.transaction)
    if actual != previous:
        raise ValueError("the supplied payment outputs differ from the actual mined parents")
    fixture.record("payment", payment, (True, True, True))
    literal = fixture.cases["payment"]
    tx = payment.transaction
    replay = {key: literal[key] for key in ("chain_gang", "chain_gang_inputs", "node_verifyscript")}
    if compact_opening:
        tx = compact_parent(tx, preparation.serialize())
        replay = fixture.check(tx, actual, (True, True, True))
    admission = demo.mine(tx)
    settlement = {
        "txid": tx.txid(), "wire_bytes": len(tx.serialize()), "fee_sats": literal["fee_sats"],
        "holder_unlock_bytes": len(tx.inputs[0].script), "proof_packet_bytes": literal["proof_packet_bytes"],
        "proof_sha256": literal["proof_sha256"], "snarkjs_verified": literal["snarkjs_verified"],
        "inclusion": admission["inclusion"], "mempool": admission["mempool"], "mined": admission["mined"],
        "settlement_and_verifier_preparation_bytes": len(tx.serialize()) + len(preparation.serialize()),
        **replay,
    }
    (fixture.proof_build.output / "mined-payment.json").write_text(
        json.dumps({"transaction_hex": tx.serialize().hex(), **settlement}, indent=2) + "\n", encoding="utf-8",
    )
    return {
        "script_code_sha256": sha256(fixture.code).hexdigest(),
        "script_code_bytes": len(fixture.code),
        "verifier_lock_sha256": sha256(fixture.verifier_lock).hexdigest(),
        "issuance": {"replay": issuance_replay, "wire_bytes": len(issue.serialize()),
                     "inclusion": issuance["inclusion"]},
        "verifier_preparation": {"replay": preparation_replay, "wire_bytes": len(preparation.serialize()),
                                 "inclusion": funded_verifier["inclusion"]},
        "settlement": settlement,
        **({"same_signed_literal_settlement": {
            "settlement_and_verifier_preparation_bytes": literal["wire_bytes"] + len(preparation.serialize()),
            **literal,
        }} if compact_opening else {}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("setup", "proof_tools", "output"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path, required=True)
    parser.add_argument("--approved-setup-sha256", required=True)
    parser.add_argument("--fixed-policy-lock", type=Path, help="use this tested verifier lock for CR07")
    parser.add_argument("--approved-fixed-policy-lock-sha256")
    parser.add_argument("--compact-opening", action="store_true", help="mine both profiles with exact parents reconstructed")
    args = parser.parse_args()
    if sha256((args.setup / "build.json").read_bytes()).hexdigest() != args.approved_setup_sha256:
        parser.error("Groth16 setup manifest differs from the locally approved test setup")
    fixed_lock = None
    if args.fixed_policy_lock is not None:
        fixed_lock = args.fixed_policy_lock.read_bytes()
        if sha256(fixed_lock).hexdigest() != args.approved_fixed_policy_lock_sha256:
            parser.error("fixed policy verifier differs from its locally approved lock digest")
    args.output.mkdir(parents=True, exist_ok=True)
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
    demo = RegtestDemo(node)
    results = {}
    for profile, fixture_type in (("CR06", SharedFixture), ("CR07", CandidateFixture)):
        build = load_proof_build(args.setup, args.proof_tools, args.output / profile)
        if profile == "CR07" and fixed_lock is not None:
            if not fixed_lock.endswith(asm("OP_CODESEPARATOR") + build.script_code):
                raise ValueError("fixed policy verifier must preserve the approved companion scriptCode")
            (build.output / "fixed-policy-verifier.script").write_bytes(fixed_lock)
            build = replace(build, verifier_lock=fixed_lock, verifier_field_hash=sha256(blob(fixed_lock)).digest())
        fixture = fixture_type(node, build)
        results[profile] = mine_payment(demo, fixture, compact_opening=args.compact_opening)
    original, candidate = (results[profile]["settlement"] for profile in ("CR06", "CR07"))
    if original["fee_sats"] != candidate["fee_sats"]:
        raise ValueError("the payment fixtures paid different fees")
    report = {
        "scope": "isolated BSV regtest, new test issuance and full 1→1 payment per profile",
        "bsv_node_version": node.version,
        "node_profile": os.environ.get("SCRIPT_LAB_REGTEST_PROFILE"),
        "chain_gang": fixture.chain_gang,
        "setup_manifest_sha256": args.approved_setup_sha256,
        "saved_settlement_bytes": original["wire_bytes"] - candidate["wire_bytes"],
        "profiles": results,
    }
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Both payments mined. CR07 saved {report['saved_settlement_bytes']} settlement bytes.")


if __name__ == "__main__":
    main()
