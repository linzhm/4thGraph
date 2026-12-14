"""4thGraph WASM auction witnesses against the public transaction fixture."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from build_direct_fixed import build
from namespace_project.direct_claim_model import AssumedPair, preview_step, preview_resumed_bid, reopen_projection
from namespace_project.direct_fixed_bid import tx
from namespace_project.direct_fixed_delivery import free_output, prepare_open, prepare_settle
from namespace_project.direct_fixed_source import compile_source
from namespace_project.direct_fixed_wasm import DirectAuctionWasm
from verify_direct_fixed_bid_node import load_fixture, PROFILE
from fourthgraph.workflow.project_contract import wire_tx


class DirectAuctionWasmTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory(prefix="direct-auction-wasm-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        checkout = Path(__file__).resolve().parents[3]
        package = Path(cls.temp.name) / "package"
        manifest = build(checkout, package)["package"]
        cls.adapter = DirectAuctionWasm(package / "manifest.json", manifest["sha256"])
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
        # The archive has the OPEN and sponsor, but omits OPEN's Free parent.
        cls.open_free = tx.Transaction((tx.Input(b"\x44" * 32, 0),), (free_output(cls.policy),))
        cls.open_funding_vout = cls.parent.inputs[1].vout
        cls.open_fee = cls.funding.outputs[cls.open_funding_vout].value - cls.policy.price_floor
        cls.open_options = dict(bidder=old[33:53], zone=old[53:85],
                                gate_height=int.from_bytes(old[93:97], "little"),
                                min_fee_sats=cls.open_fee, max_fee_sats=cls.open_fee)
        cls.opening = prepare_open(cls.policy, cls.open_free.serialize(), 0, cls.funding.serialize(),
                                   cls.open_funding_vout, **cls.open_options)
        cls.settle_fee = 100_000
        cls.settle_funding = tx.Transaction((tx.Input(b"\x55" * 32, 0),), (tx.Output(cls.settle_fee, b"\x51"),))
        cls.settle = prepare_settle(cls.policy, cls.actual.serialize(), cls.settle_funding.serialize(), 0,
                                    min_fee_sats=cls.settle_fee, max_fee_sats=cls.settle_fee)

    def request(self, index=0):
        return self.adapter.request(self.parent.serialize(), self.funding.serialize(), self.candidate, index,
                                    self.table, self.fee, self.fee)

    def open_request(self, candidate):
        return self.adapter.request(self.open_free.serialize(), self.funding.serialize(), candidate, 0, None,
                                    self.open_fee, self.open_fee, path="open")

    def test_open_matches_reference_without_table(self):
        candidate = self.opening.transaction
        built = self.adapter.construct_open(self.policy, self.open_free.serialize(), 0, self.funding.serialize(),
                                            self.open_funding_vout, **self.open_options)
        self.assertEqual(built, self.opening)
        request = self.open_request(candidate)
        self.assertNotIn("weight_table", request)
        approved = self.adapter.prepare(request, self.open_free, self.funding, candidate, 0)
        self.assertEqual(approved["opening_table"], self.opening.opening_table.hex())
        self.assertEqual(self.adapter.witness(request, approved), self.opening.covenant_script_sigs[0])

    def test_open_checks_actual_inputs_pair_and_ordered_payments(self):
        host = self.adapter.host
        candidate = self.opening.transaction
        request = self.open_request(candidate)
        approved = self.adapter.prepare(request, self.open_free, self.funding, candidate, 0)
        stale = {"prepared": approved["prepared"], "context": approved["context"], "authorizations": []}

        def flip_pair_field(offset, count):
            changed = []
            for output in candidate.outputs[:count]:
                lock = bytearray(output.script)
                lock[offset] ^= 1
                changed.append(replace(output, script=bytes(lock)))
            return replace(candidate, outputs=tuple(changed) + candidate.outputs[count:])

        reordered_payments = list(candidate.outputs)
        reordered_payments[2:4] = reversed(reordered_payments[2:4])
        changed_payments = list(candidate.outputs)
        changed_payments[2] = replace(changed_payments[2], value=changed_payments[2].value - 1)
        changed_payments[-1] = replace(changed_payments[-1], value=changed_payments[-1].value + 1)
        wrong_sponsor = replace(self.funding, locktime=self.funding.locktime + 1)
        other_free = replace(self.open_free, locktime=self.open_free.locktime + 1)
        mutations = (
            ("round not bound to Free", flip_pair_field(3, 2)),
            ("initial cumulative weight", flip_pair_field(131, 2)),
            ("unmatched pair", flip_pair_field(55, 1)),
            ("output order", replace(candidate, outputs=tuple(reordered_payments))),
            ("redistributed amount", replace(candidate, outputs=tuple(changed_payments))),
            ("funding repeats Free", replace(candidate, inputs=(candidate.inputs[0], candidate.inputs[0]))),
            ("missing sponsor output", replace(candidate, inputs=(candidate.inputs[0],
                                          replace(candidate.inputs[1], vout=len(self.funding.outputs))))),
            ("nonfinal input", replace(candidate, inputs=(replace(candidate.inputs[0], sequence=0xFFFFFFFE),
                                                          candidate.inputs[1]))),
            ("locktime", replace(candidate, locktime=1)),
        )
        changes = [(name, {"transaction": wire_tx(changed)}) for name, changed in mutations]
        changes += [("wrong Free transaction", {"previous_tx": other_free.serialize().hex()}),
                    ("wrong sponsor transaction", {"funding_tx": wrong_sponsor.serialize().hex()}),
                    ("fee outside range", {"min_fee_sats": self.open_fee + 1, "max_fee_sats": self.open_fee + 1}),
                    ("unexpected table", {"weight_table": self.opening.opening_table.hex()})]
        for name, changed in changes:
            with self.subTest(change=name):
                self.assertNotEqual(host.call("prepare_spend", request | changed)["status"], "Prepared")
                self.assertNotEqual(host.call("build_script_sig", request | changed | stale)["status"], "Built")

    def test_open_rejects_stale_candidate_or_context(self):
        candidate = self.opening.transaction
        request = self.open_request(candidate)
        approved = self.adapter.prepare(request, self.open_free, self.funding, candidate, 0)
        stale = {"prepared": approved["prepared"], "context": approved["context"], "authorizations": []}
        options = self.open_options | {"zone": b"\x77" * 32}
        new_open = prepare_open(self.policy, self.open_free.serialize(), 0, self.funding.serialize(),
                                self.open_funding_vout, **options)
        for changed in (request | {"min_fee_sats": 1}, self.open_request(new_open.transaction)):
            self.assertEqual(self.adapter.host.call("prepare_spend", changed)["status"], "Prepared")
            self.assertEqual(self.adapter.host.call("build_script_sig", changed | stale)["status"], "CandidateMismatch")

    def test_actual_transaction_witnesses_and_funding_digest(self):
        built = self.adapter.construct_bid(self.policy, self.parent.serialize(), self.funding.serialize(),
                                       self.actual.inputs[2].vout, self.table, **self.options)
        self.assertEqual(built.transaction.serialize(), self.candidate.serialize())
        self.assertEqual(built.covenant_script_sigs, tuple(i.script for i in self.actual.inputs[:2]))
        for index in (0, 1):
            request = self.request(index)
            prepared = self.adapter.prepare(request, self.parent, self.funding, self.candidate, index)
            self.assertEqual(self.adapter.witness(request, prepared), self.actual.inputs[index].script)

    def test_reopened_model_matches_ordinary_wasm_bid(self):
        # Synthetic phase, existing public transaction bytes. WASM checks only the template.
        delay = 365 * 86400
        race = preview_step(self.policy, self.parent.serialize(), action="reopen",
                            delay_seconds=delay, elapsed_seconds=delay,
                            assumed=AssumedPair(self.parent.txid(), 200, 60000, (True, True)))
        projection = reopen_projection(self.policy, self.parent)
        funding = self.funding.serialize()
        vout = self.actual.inputs[2].vout
        result = preview_resumed_bid(self.policy, self.parent, race=race,
                                     confirmed_projection=projection.txid(), funding_raw=funding,
                                     funding_vout=vout, table=self.table, **self.options)
        built = self.adapter.construct_bid(self.policy, projection.serialize(), funding, vout,
                                           self.table, **self.options)
        self.assertEqual(result["unsigned_bid_sha256"], sha256(built.transaction.serialize()).hexdigest())
        self.assertEqual(result["successor"]["table_sha256"], sha256(built.successor_table).hexdigest())
        self.assertEqual(built.transaction.outputs, self.candidate.outputs)
        self.assertNotEqual(built.transaction.inputs[:2], self.candidate.inputs[:2])

    def test_later_bid_updates_existing_participant_weight(self):
        first = self.adapter.construct_bid(self.policy, self.parent.serialize(), self.funding.serialize(),
                                       self.actual.inputs[2].vout, self.table, **self.options)
        old_bidder = self.parent.outputs[0].script[35:55]
        price = self.quote + (self.quote + 15) // 16
        funding = tx.Transaction((tx.Input(b"\x55" * 32, 0),), (tx.Output(price + 1000, b"\x51"),))
        later = self.adapter.construct_bid(self.policy, self.actual.serialize(), funding.serialize(), 0,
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

    def settle_request(self, index):
        return self.adapter.request(self.actual.serialize(), self.settle_funding.serialize(),
                                    self.settle.transaction, index, None, self.settle_fee, self.settle_fee,
                                    path="settle")

    def test_settle_matches_reference_without_table(self):
        built = self.adapter.construct_settle(self.policy, self.actual.serialize(), self.settle_funding.serialize(),
                                              0, min_fee_sats=self.settle_fee, max_fee_sats=self.settle_fee)
        self.assertEqual(built, self.settle)
        for index in (0, 1):
            request = self.settle_request(index)
            self.assertNotIn("weight_table", request)
            approved = self.adapter.prepare(request, self.actual, self.settle_funding, self.settle.transaction, index)
            self.assertNotIn("successor_table", approved)
            self.assertEqual(self.adapter.witness(request, approved), self.settle.covenant_script_sigs[index])

    def test_settle_binds_two_inputs_fee_and_exact_lease(self):
        host = self.adapter.host
        candidate = self.settle.transaction
        alternate_funding = replace(self.settle_funding, inputs=(tx.Input(b"\x66" * 32, 0),))
        changed_outputs = []
        lease = candidate.outputs[0]
        for name, offset in (("round", 3), ("owner", 35), ("zone", 55), ("term", 87), ("free_hash", 99)):
            lock = bytearray(lease.script)
            lock[offset] ^= 1
            changed_outputs.append((name, (replace(lease, script=bytes(lock)),)))
        changed_outputs += [("amount", (replace(lease, value=lease.value - 1),)),
                            ("extra_output", candidate.outputs + (tx.Output(0, b"\x51"),))]
        mutations = [(name, replace(candidate, outputs=outputs)) for name, outputs in changed_outputs]
        mutations += [
            ("locktime", replace(candidate, locktime=candidate.locktime - 1)),
            ("funding_sequence", replace(candidate, inputs=candidate.inputs[:2]
                                         + (replace(candidate.inputs[2], sequence=0xFFFFFFFE),))),
            ("other_pair_input", replace(candidate, inputs=(candidate.inputs[0],
                                         replace(candidate.inputs[1], txid=b"\x61" * 32), candidate.inputs[2]))),
        ]
        for index in (0, 1):
            request = self.settle_request(index)
            approved = self.adapter.prepare(request, self.actual, self.settle_funding, candidate, index)
            stale = {"prepared": approved["prepared"], "context": approved["context"], "authorizations": []}
            changes = [(name, {"transaction": wire_tx(changed)}) for name, changed in mutations]
            changes += [("wrong_funding", {"funding_tx": alternate_funding.serialize().hex()}),
                        ("fee", {"min_fee_sats": self.settle_fee + 1, "max_fee_sats": self.settle_fee + 1}),
                        ("unexpected_table", {"weight_table": self.table.hex()})]
            for name, changed in changes:
                with self.subTest(index=index, changed=name):
                    self.assertNotEqual(host.call("prepare_spend", request | changed)["status"], "Prepared")
                    self.assertNotEqual(host.call("build_script_sig", request | changed | stale)["status"], "Built")
            self.assertEqual(host.call("build_script_sig", request | stale | {"min_fee_sats": 1})["status"],
                             "CandidateMismatch")


if __name__ == "__main__":
    unittest.main()
