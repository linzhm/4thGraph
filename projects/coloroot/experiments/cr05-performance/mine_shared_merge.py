"""Mine matched CR05 and CR06 distinct-parent merges with genuine companion proofs."""

import argparse
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path

from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import script_operations
from projects.coloroot.protocol.spend import UTXO

from benchmark_openings import charter_encoder
from managed_fresh_controls import load_proof_build
from managed_shared_controls import SharedFixture
from mine_compact_payment import FundedFixture
from reconstruct_outputs import reconstruct_ordered_unlock
from regtest import RegtestDemo


class FundedSharedFixture(FundedFixture, SharedFixture):
    edition = 6


def mine_profile(fixture, encode_parent, directory):
    directory.mkdir()
    stages, raw = {}, {}

    def mine_step(label, inputs, owners, outputs):
        companion = fixture.companion(label)
        preparation = fixture.blocks["verifier-preparation"]
        original = fixture.spend(label, inputs, owners, outputs, companion)
        actual = fixture.demo.parents(original)
        program = encode_parent(companion.parent.serialize())
        final = original
        openings = []
        for vin in range(len(inputs)):
            field = tuple(script_operations(original.inputs[vin].script))[3]
            opens_parent = field != b"\x00"
            compact = reconstruct_ordered_unlock(original, vin, edition=fixture.edition,
                                                 verifier_parent_program=program if opens_parent else None)
            if evaluate(compact) != evaluate(original.inputs[vin].script):
                raise ValueError(f"{label} changed the exact covenant entry stack at vin {vin}")
            final = final.with_script(vin, compact)
            openings.append({"vin": vin, "literal_bytes": len(field),
                             "compact_bytes": len(program) if opens_parent else 1, "opens_parent": opens_parent})
        count = sum(row["opens_parent"] for row in openings)
        if count != (len(inputs) if fixture.edition == 5 else 1):
            raise ValueError("the number of authenticated verifier openings differs from the profile")
        if final.inputs[len(inputs):] != original.inputs[len(inputs):]:
            raise ValueError("compact encodings changed the proof input or sponsor signature")
        votes = fixture.check(final, actual, (True,) * len(actual))
        inclusion = fixture.demo.mine(final, require_block=False)
        fee = sum(coin.output.value for coin in actual) - sum(output.value for output in final.outputs)
        stages[label] = {
            "literal_bytes": len(original.serialize()), "compact_bytes": len(final.serialize()),
            "satoshi_fee": fee, "verifier_parent_bytes": len(companion.parent.serialize()),
            "settlement_and_preparation_bytes": len(final.serialize()) + len(companion.parent.serialize()),
            "parent_openings": openings, "literal_txid": original.txid(),
            "proof_packet_bytes": fixture.cases[label]["proof_packet_bytes"],
            "proof_sha256": fixture.cases[label]["proof_sha256"], "script_replay": votes,
            "prep_inclusion": preparation["inclusion"],
            "payment_admission": {key: item for key, item in inclusion.items() if key != "raw"},
        }
        for tx in (original, final, *(coin.parent for coin in actual)):
            raw[tx.txid()] = tx.serialize().hex()
        (directory / "progress.json").write_text(json.dumps(stages, indent=2) + "\n", encoding="utf-8")
        if not inclusion["mined"]:
            raise ValueError(f"{label}: {inclusion.get('rpc_message', 'not mined')}")
        print(f"CR0{fixture.edition} {label} {final.txid()} at {inclusion['height']} ({len(final.serialize())} bytes)",
              flush=True)
        return final

    token = fixture.issue()
    raw[token.parent.txid()] = token.parent.serialize().hex()
    split = mine_step("split", (token,), ("alice",), (fixture.coin(4_000, "bob"), fixture.coin(6_000, "operator")))
    left = mine_step("left", (UTXO(split, 0),), ("bob",), (fixture.coin(4_000, "alice"),))
    right = mine_step("right", (UTXO(split, 1),), ("operator",), (fixture.coin(6_000, "bob"),))
    if left.txid_wire() == right.txid_wire():
        raise ValueError("merge must spend independently mined parent transactions")
    merged = mine_step("merge", (UTXO(left, 0), UTXO(right, 0)), ("alice", "bob"), (fixture.coin(10_000, "review"),))
    with lzma.open(directory / "transactions.json.xz", "xt", encoding="utf-8") as destination:
        json.dump(raw, destination, sort_keys=True)
    return {"issuance": fixture.blocks["test-issuance"]["inclusion"], "cases": stages,
            "merged_sats": merged.outputs[0].value, "compiled_covenant_sha256": sha256(fixture.code).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("setup", "proof_tools", "output", "charter_checkout"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path, required=True)
    parser.add_argument("--approved-setup-sha256", required=True)
    parser.add_argument("--edition", choices=("cr05", "cr06"), help="run a single profile on the isolated node")
    args = parser.parse_args()
    if sha256((args.setup / "build.json").read_bytes()).hexdigest() != args.approved_setup_sha256:
        parser.error("Groth16 setup manifest differs from local approval")
    args.output.mkdir(parents=True, exist_ok=True)
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
    demo = RegtestDemo(node)
    encode_parent = charter_encoder(args.charter_checkout)
    profiles = {}
    for edition, fixture in (("cr05", FundedFixture), ("cr06", FundedSharedFixture)):
        if args.edition and args.edition != edition:
            continue
        build = load_proof_build(args.setup, args.proof_tools, args.output / "proof" / edition)
        profiles[edition] = mine_profile(fixture(demo, build), encode_parent, args.output / edition)
    result = {"scope": "isolated BSV regtest, 10,000-satoshi distinct-parent merges", "profiles": profiles}
    if len(profiles) == 2:
        baseline, candidate = (profiles[name]["cases"]["merge"] for name in ("cr05", "cr06"))
        if baseline["satoshi_fee"] != candidate["satoshi_fee"]:
            raise ValueError("comparison must pay the same absolute sponsor fee")
        result.update(merge_literal_bytes_saved=baseline["literal_bytes"] - candidate["literal_bytes"],
                      merge_compact_bytes_saved=baseline["compact_bytes"] - candidate["compact_bytes"])
    (args.output / "report.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
