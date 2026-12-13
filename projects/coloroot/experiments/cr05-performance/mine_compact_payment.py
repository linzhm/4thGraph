"""Mine a CR05 test issuance and optimized payment on a peerless Chronicle node."""

import argparse
from hashlib import new, sha256
import json
import os
from pathlib import Path

from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.script import push
from projects.coloroot.protocol.spend import UTXO, build_spend
from fourthgraph.bsv.transaction import Output, blob
from fourthgraph.compiler.source import evaluate

from benchmark_openings import charter_encoder
from managed_fresh_controls import Fixture, SIGHASH, load_proof_build
from reconstruct_outputs import reconstruct_ordered_unlock
from regtest import RegtestDemo


class FundedFixture(Fixture):
    edition = 5

    def __init__(self, demo, build):
        super().__init__(demo.node, build)
        self.demo = demo
        self.blocks = {}

    def funding(self, label, output):
        if label.startswith("verifier-"):
            output = Output(500_000, output.script)
        elif label.startswith("sponsor-"):
            output = Output(370_000, output.script)
        tx, self.blocks[label] = self.demo.fund((output,))
        return UTXO(tx, 0)

    def companion(self, label):
        coin = super().companion(label)
        self.blocks["verifier-preparation"] = self.demo.mine(coin.parent)
        return coin

    def issue(self):
        issuer_key = self.keys.public["alice"]
        issuer_lock = p2pkh_lock(new("ripemd160", sha256(issuer_key).digest()).digest())
        anchor = self.funding("issuance-anchor", Output(10_000, issuer_lock))
        sponsor = self.funding("sponsor-issuance", Output(370_000, self.sponsor_lock))
        self.identity, = evaluate(
            self.constructor.words[f"cr0{self.edition}-identity"], anchor.outpoint.txid + anchor.vout.to_bytes(4, "little"),
            self.proof_build.policy_digest, sha256(blob(self.verifier_lock)).digest(), self.keys.public["operator"],
        )
        draft = build_spend((anchor, sponsor), (self.coin(10_000, "alice"), Output(320_000, self.sponsor_lock)))
        signature = self.signature(draft, 0, anchor, "alice", issuer_lock)
        signed = draft.with_script(0, push(signature + bytes((SIGHASH,))) + push(issuer_key))
        signed = signed.with_script(1, self.fee_witness(draft, 1, sponsor))
        self.check(signed, (anchor, sponsor), (True, True))
        self.blocks["test-issuance"] = self.demo.mine(signed)
        return UTXO(signed, 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("setup", "proof_tools", "output", "charter_checkout"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path, required=True)
    parser.add_argument("--approved-setup-sha256", required=True)
    args = parser.parse_args()
    if sha256((args.setup / "build.json").read_bytes()).hexdigest() != args.approved_setup_sha256:
        parser.error("Groth16 setup manifest differs from local approval")
    args.output.mkdir(parents=True, exist_ok=True)
    build = load_proof_build(args.setup, args.proof_tools, args.output / "proof")
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
    demo = RegtestDemo(node)
    fixture = FundedFixture(demo, build)
    token = fixture.issue()
    companion = fixture.companion("compact-payment")
    original = fixture.spend("compact-payment", (token,), ("alice",), (fixture.coin(10_000, "bob"),), companion)
    actual = demo.parents(original)
    program = charter_encoder(args.charter_checkout)(companion.parent.serialize())
    candidate = original.with_script(0, reconstruct_ordered_unlock(original, 0, verifier_parent_program=program))
    script = fixture.check(candidate, actual, (True, True, True))
    admission = demo.mine(candidate, require_block=False)
    fee = sum(coin.output.value for coin in actual) - sum(output.value for output in candidate.outputs)
    report = {
        "scope": "isolated regtest CR05 test issuance and functional unlocking payment",
        "test_issuance": fixture.blocks["test-issuance"]["inclusion"],
        "verifier_preparation": fixture.blocks["verifier-preparation"]["inclusion"],
        "verifier_preparation_bytes": len(companion.parent.serialize()),
        "literal_payment_bytes": len(original.serialize()),
        "compact_payment_bytes": len(candidate.serialize()),
        "satoshi_fee": fee,
        "groth16": fixture.cases["compact-payment"],
        "script_replay": script,
        "admission": admission,
    }
    (args.output / "regtest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not admission["mined"]:
        raise ValueError(admission.get("rpc_message", "optimized CR05 payment did not enter a block"))
    print(f"{candidate.txid()} mined at {admission['height']}: {report['compact_payment_bytes']} bytes")


if __name__ == "__main__":
    main()
