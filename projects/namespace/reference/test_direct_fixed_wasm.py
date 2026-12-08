"""4thGraph WASM BID against the committed public transaction fixture."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from build_direct_fixed import build
from namespace_project.direct_fixed_bid import tx
from namespace_project.direct_fixed_source import compile_source
from namespace_project.direct_fixed_wasm import DirectBidWasm
from verify_direct_fixed_bid_node import load_fixture, PROFILE
from fourthgraph.workflow.project_contract import wire_tx


class DirectBidWasmTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory(prefix="direct-bid-wasm-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        checkout = Path(__file__).resolve().parents[3]
        package = Path(cls.temp.name) / "package"
        manifest = build(checkout, package)["package"]
        cls.adapter = DirectBidWasm(package / "manifest.json", manifest["sha256"])
        profile = json.loads(PROFILE.read_bytes())
        cls.payees = tuple(bytes.fromhex(x) for x in profile["prefix_payees"])
        cls.policy = compile_source(bytes.fromhex(profile["chain_id"]), cls.payees)
        confirmed = load_fixture()["confirmed"]
        cls.parent, cls.funding, cls.actual = tuple(tx.Transaction.parse(bytes.fromhex(confirmed[name]["transaction_hex"]))
                                                    for name in ("open_mo", "root", "bid_mo"))
        cls.candidate = replace(cls.actual, inputs=tuple(replace(item, script=b"") for item in cls.actual.inputs))
        old, new = cls.parent.outputs[0].script[2:139], cls.actual.outputs[0].script[2:139]
        cls.table = old[33:53] + old[85:93]
        cls.quote = int.from_bytes(new[85:93], "little")
        cls.fee = cls.funding.outputs[cls.actual.inputs[2].vout].value - cls.quote
        cls.options = dict(bidder=new[33:53], zone=new[53:85], quote=cls.quote, prefix_payees=cls.payees,
                           min_fee_sats=cls.fee, max_fee_sats=cls.fee)

    def request(self, index=0):
        return self.adapter.request(self.parent.serialize(), self.funding.serialize(), self.candidate, index,
                                    self.table, self.fee, self.fee)

    def test_actual_transaction_witnesses_and_funding_digest(self):
        built = self.adapter.construct(self.policy, self.parent.serialize(), self.funding.serialize(),
                                       self.actual.inputs[2].vout, self.table, **self.options)
        self.assertEqual(built.transaction.serialize(), self.candidate.serialize())
        self.assertEqual(built.covenant_script_sigs, tuple(i.script for i in self.actual.inputs[:2]))
        for index in (0, 1):
            request = self.request(index)
            prepared = self.adapter.prepare(request, self.parent, self.funding, self.candidate, index)
            self.assertEqual(self.adapter.witness(request, prepared), self.actual.inputs[index].script)

    def test_later_bid_updates_existing_participant_weight(self):
        first = self.adapter.construct(self.policy, self.parent.serialize(), self.funding.serialize(),
                                       self.actual.inputs[2].vout, self.table, **self.options)
        old_bidder = self.parent.outputs[0].script[35:55]
        price = self.quote + (self.quote + 15) // 16
        funding = tx.Transaction((tx.Input(b"\x55" * 32, 0),), (tx.Output(price + 1000, b"\x51"),))
        later = self.adapter.construct(self.policy, self.actual.serialize(), funding.serialize(), 0,
                                       first.successor_table, bidder=old_bidder, zone=b"\x77" * 32,
                                       quote=price, prefix_payees=self.payees, min_fee_sats=1000,
                                       max_fee_sats=1000)
        self.assertEqual(len(later.successor_table), len(first.successor_table))
        self.assertEqual(len(later.covenant_script_sigs), 2)

    def test_mutations_and_stale_approval(self):
        request = self.request()
        prepared = self.adapter.prepare(request, self.parent, self.funding, self.candidate, 0)
        host = self.adapter.host
        changes = (
            ("missing_table", {k: v for k, v in request.items() if k != "weight_table"}),
            ("wrong_table", request | {"weight_table": (self.table[:-1] + bytes([self.table[-1] ^ 1])).hex()}),
            ("wrong_parent", request | {"previous_tx": (self.parent.serialize()[:-1] + b"\xff").hex()}),
            ("wrong_funding", request | {"funding_tx": (self.funding.serialize()[:-1] + b"\xff").hex()}),
            ("fee_bounds", request | {"min_fee_sats": self.fee + 1, "max_fee_sats": self.fee + 2}),
        )
        for label, changed in changes:
            with self.subTest(label=label):
                self.assertNotEqual(host.call("prepare_spend", changed)["status"], "Prepared")
                stale = changed | {"prepared": prepared["prepared"], "context": prepared["context"]}
                self.assertNotEqual(host.call("build_script_sig", stale)["status"], "Built")
        mutants = (
            ("actual_input", replace(self.candidate, inputs=(replace(self.candidate.inputs[0], txid=b"\x41" * 32),) + self.candidate.inputs[1:])),
            ("payment_address", replace(self.candidate, outputs=self.candidate.outputs[:2] + (replace(self.candidate.outputs[2], script=b"\x51"),) + self.candidate.outputs[3:])),
            ("payment_amount", replace(self.candidate, outputs=self.candidate.outputs[:2] + (replace(self.candidate.outputs[2], value=self.candidate.outputs[2].value-1),) + self.candidate.outputs[3:])),
        )
        for label, candidate in mutants:
            with self.subTest(label=label):
                changed = request | {"transaction": wire_tx(candidate)}
                self.assertNotEqual(host.call("prepare_spend", changed)["status"], "Prepared")
                stale = changed | {"prepared": prepared["prepared"], "context": prepared["context"]}
                self.assertNotEqual(host.call("build_script_sig", stale)["status"], "Built")
        changed = request | {"min_fee_sats": 1}
        self.assertEqual(host.call("prepare_spend", changed)["status"], "Prepared")
        stale = changed | {"prepared": prepared["prepared"], "context": prepared["context"]}
        self.assertEqual(host.call("build_script_sig", stale)["status"], "CandidateMismatch")


if __name__ == "__main__":
    unittest.main()
