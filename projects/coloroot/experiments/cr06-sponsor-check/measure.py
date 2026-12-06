"""Compare the CR06 covenant and the shared sponsor-check candidate."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path

from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.spend import build_spend
from fourthgraph.bsv.transaction import Output
from fourthgraph.compiler.api import BuildRequest, build
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.source import evaluate

from managed_fresh_controls import FORTH, FREEZE, TRANSFER, UNFREEZE
from managed_shared_controls import SharedFixture, _negative_cases, _positive_cases


LOCAL = Path(__file__).resolve().parent
CANDIDATE_SOURCE = LOCAL / "settlement.fth"
BASELINE_SOURCE = FORTH / "settlement-managed-shared.fth"


def compiled_body(source, optimize):
    artifact = build(BuildRequest(source, entry="settle", options={"optimize": optimize}))["artifact"]
    return bytes.fromhex(artifact["script_hex"])


class CandidateFixture(SharedFixture):
    def __init__(self, node, proof_build=None):
        super().__init__(node, proof_build)
        self.constructor = ScriptBuilder.from_file(LOCAL / "constructor.fth")
        self.code = self.constructor.emit("cr07-settlement-code", compiled_body(CANDIDATE_SOURCE, "dataflow"))
        self.identity = self.make_identity(*self.identity_fields())

    def make_identity(self, anchor, rule, verifier_commitment, manager):
        # SharedFixture's initializer first prepares the baseline identity.
        word = self.constructor.words.get("cr07-identity") or self.constructor.words["cr06-identity"]
        identity, = evaluate(word, anchor, rule, verifier_commitment, manager)
        return identity

    def coin(self, sats, holder, *, frozen=False, identity=None):
        identity = self.identity if identity is None else identity
        owner, status = self.keys.public[holder], bytes((int(frozen),))
        lock = self.constructor.emit("cr07-token-lock", identity, owner, status, self.code)
        output = Output(sats, lock)
        wire, = evaluate(self.constructor.words["cr07-token-output"], sats, identity, owner, status, self.code)
        if wire != output.serialize():
            raise ValueError("Forth did not serialize the exact TxOut")
        return output

    def with_holder_witness(self, tx, vin, witness):
        return tx.with_script(vin, self.constructor.emit("cr07-holder-unlock", *witness.fields()))


def sponsor_controls(fixture, initial, frozen, left, right):
    """Exercise the moved assertion on every action and both output lengths."""
    coin = fixture.coin
    verifier = fixture.companion("sponsor-controls")
    cases = (
        ("payment", (initial,), ("alice",), (coin(10_000, "bob"),), TRANSFER),
        ("split", (initial,), ("alice",), (coin(4_000, "alice"), coin(6_000, "bob")), TRANSFER),
        ("merge", (left, right), ("alice", "bob"), (coin(10_000, "alice"),), TRANSFER),
        ("freeze", (initial,), ("operator",), (coin(10_000, "alice", frozen=True),), FREEZE),
        ("unfreeze", (frozen,), ("operator",), (coin(10_000, "alice"),), UNFREEZE),
    )
    for label, tokens, holders, outputs, action in cases:
        positive = (True,) * (len(tokens) + 2)
        rejected = (False,) * len(tokens) + (True, True)
        exact_fee = fixture.funding(f"exact-{label}", Output(1_000, fixture.sponsor_lock))
        previous = (*tokens, exact_fee, verifier)
        signed = fixture.assemble(label, build_spend(previous, outputs), previous, holders, action=action)
        fixture.record(f"no-sponsor-change-{label}", signed, positive)

        draft, previous = fixture.prepare(f"redirect-{label}", tokens, outputs, verifier)
        redirected = replace(draft, outputs=(*outputs, Output(49_000, p2pkh_lock(bytes(20)))))
        signed = fixture.assemble(label, redirected, previous, holders, action=action)
        fixture.record(f"redirect-sponsor-change-{label}", signed, rejected)

        if action != TRANSFER:
            extra = replace(draft, outputs=(*outputs, coin(1, "alice"), Output(48_999, fixture.sponsor_lock)))
            signed = fixture.assemble(label, extra, previous, holders, action=action)
            fixture.record(f"extra-management-output-{label}", signed, rejected)

    draft, previous = fixture.prepare("wrong-sponsor-opening", (initial,), (coin(10_000, "bob"),), verifier)
    correct = fixture.assemble("wrong-sponsor-opening", draft, previous, ("alice",))
    impostor = fixture.funding("sponsor-lookalike", previous[-2].output)
    witness = replace(correct.holder_witnesses[0], sponsor_parent=impostor.parent.serialize())
    signed = replace(correct, transaction=fixture.with_holder_witness(correct.transaction, 0, witness),
                     holder_witnesses=(witness,))
    fixture.record("wrong-sponsor-opening", signed, (False, True, True))


def measurements(node):
    baseline, candidate = SharedFixture(node), CandidateFixture(node)
    for fixture in (baseline, candidate):
        parents = _positive_cases(fixture)
        _negative_cases(fixture, *parents)
        sponsor_controls(fixture, *parents)

    profiles = {
        "CR06 safe": baseline.code,
        "CR06 dataflow": baseline.constructor.emit("cr06-settlement-code", compiled_body(BASELINE_SOURCE, "dataflow")),
        "CR07 safe": candidate.constructor.emit("cr07-settlement-code", compiled_body(CANDIDATE_SOURCE, "safe")),
        "CR07 dataflow": candidate.code,
    }
    comparison = {}
    fields = ("chain_gang", "chain_gang_inputs", "node_verifyscript", "blocked_vins", "fee_sats")
    for name, source in baseline.cases.items():
        target = candidate.cases[name]
        if any(source.get(field) != target.get(field) for field in fields):
            raise ValueError(f"{name}: candidate changed an input verdict or fee")
        comparison[name] = {
            "CR06": {key: source[key] for key in ("txid", "wire_bytes", "holder_unlock_bytes")},
            "CR07": {key: target[key] for key in ("txid", "wire_bytes", "holder_unlock_bytes")},
            "saved_wire_bytes": source["wire_bytes"] - target["wire_bytes"],
            **{field: source[field] for field in fields if field in source},
        }
    return {
        "scope": "synthetic funding, actual holder and sponsor signatures, signature-only companion fixture",
        "chain_gang": baseline.chain_gang,
        "bsv_node_version": node.version if node else None,
        "node_mode": "verifyscript" if node else None,
        "groth16": "not_run",
        "block_inclusion": "not_run",
        "script_code": {name: {"bytes": len(code), "sha256": sha256(code).hexdigest()}
                        for name, code in profiles.items()},
        "cases": comparison,
    }, {"CR06": baseline.transactions, "CR07": candidate.transactions}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", action="store_true", help="also check every input using BSV Node verifyscript")
    parser.add_argument("--transactions", type=Path, help="write actual raw transaction maps as XZ JSON")
    args = parser.parse_args()
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if args.node else None
    if node is not None and node.call("getconnectioncount", []) != 0:
        parser.error("Script replay requires a peerless regtest node")
    report, transactions = measurements(node)
    if args.transactions is not None:
        with lzma.open(args.transactions, "wt", encoding="utf-8") as destination:
            json.dump(transactions, destination, sort_keys=True)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
