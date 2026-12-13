"""Check receipt plans against exact current wire data and ordered parents."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

try:
    from shared.token_foundry import AcceptedOutput, MissingReceiptPrerequisite, PrepareReceipt, ReuseVerifiedReceipt
except ModuleNotFoundError as error:
    if error.name not in ("shared", "shared.token_foundry"):
        raise
    raise unittest.SkipTest("provide the Foundry v1 SDK to exercise receipt planning") from error

from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Outpoint, Output, hash256

from lineage import receipt_claim
from lineage_foundry import (
    IncomingReceiptMaterial, ManagedReceiptExpectation, encode_receipt_packet, receipt_adapter, receipt_pin,
)
from lineage_inclusion import verify_lineage_inclusion
from lineage_renewal import renewal_claim
from lineage_risc0 import ReceiptReport, Risc0Verifier
from managed_controls import FEE_SATS, PACKET, ManagedFixture
from projects.coloroot.protocol.managed import prepare_transfer


class LineageFoundryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = ManagedFixture()
        self.policy = self.fixture.policy
        self.base = b"b" * 32
        self.renewal = b"r" * 32
        self.verifier = Risc0Verifier(Path(sys.executable).resolve())
        self.pin = receipt_pin(self.policy, self.verifier, base_image_id=self.base, renewal_image_id=self.renewal)
        left = self.fixture.funding("left", self.fixture.token("alice", sats=4_000))
        right = self.fixture.funding("right", self.fixture.token("bob", sats=6_000))
        sponsor = self.fixture.funding("merge sponsor", Output(50_000, self.fixture.sponsor_lock))
        successor = prepare_transfer(
            policy=self.policy, token_inputs=(UTXO(left, 0), UTXO(right, 0)),
            token_outputs=(self.fixture.token("alice", sats=10_000),), sponsor=UTXO(sponsor, 0),
            companion=UTXO(self.fixture.batch, 1), fee_sats=FEE_SATS, sponsor_key=self.fixture.keys.public["settle"],
            companion_key=self.fixture.keys.public["review"],
        )
        self.tx = successor.assemble(
            holder_signatures=tuple(self.fixture.sign(item, role)
                                    for item, role in zip(successor.holder_requests, ("alice", "bob"), strict=True)),
            sponsor_signature=self.fixture.sign(successor.sponsor_request, "settle"),
            companion_signature=self.fixture.sign(successor.companion_request, "review"),
            proof_packet=PACKET, proof_public_signals=successor.public_signals,
        )
        self.headers = {}
        self.parents = (left, right)
        self.direct = {tx.txid_wire(): (tx.serialize(), height) for tx, height in
                       ((left, 10), (right, 11), (sponsor, 9), (self.fixture.batch, 8))}
        self.predecessors = {
            f"{tx.txid()}:0": (f"proof:{i}", encode_receipt_packet(tx.serialize(), self.inclusion(tx, i + 10),
                                                                    f"fixture:{i}".encode(), renewed=bool(i)))
            for i, tx in enumerate(self.parents)
        }
        self.incoming = IncomingReceiptMaterial("in:wire", self.tx.serialize(), "in:inclusion", self.inclusion(self.tx, 12))
        self.accepted = AcceptedOutput(f"{self.tx.txid()}:0", sha256(self.tx.outputs[0].serialize()).hexdigest(),
                                       self.pin.profile_sha256)

    def inclusion(self, tx, height):
        header = bytes(36) + tx.txid_wire() + bytes(12)
        self.headers[height] = hash256(header)[::-1].hex()
        return {"height": height, "index": 0, "leaf_count": 1, "siblings": [], "header": header.hex(),
                "block_hash": self.headers[height], "txid": tx.txid()}

    def adapter(self, **overrides):
        configuration = {
            "approved": self.pin, "verifier": self.verifier, "base_image_id": self.base,
            "renewal_image_id": self.renewal, "headers": self.headers, "trusted_tip_height": 12,
            "trusted_tip_hash": self.headers[12], "lookup_incoming": lambda _: self.incoming,
            "lookup_predecessor": self.predecessors.get,
            "expectations": {self.accepted.outpoint: ManagedReceiptExpectation(
                10_000, self.fixture.keys.public["alice"], False,
            )},
        }
        return receipt_adapter(self.policy, **{**configuration, **overrides})

    @staticmethod
    def checked_fixture(verifier, path, image, journal):
        return ReceiptReport(image.hex(), journal.hex(), path.stat().st_size, 0)

    def test_plans_only_after_verifying_actual_predecessors_in_vin_order(self):
        lookup = Mock(side_effect=self.predecessors.get)
        with (patch("lineage_foundry.verify_lineage_inclusion", wraps=verify_lineage_inclusion) as incoming_check,
              patch("lineage.verify_lineage_inclusion", wraps=verify_lineage_inclusion) as parent_check,
              patch("lineage_risc0.verify_receipt", side_effect=self.checked_fixture) as verify):
            selection = self.adapter(lookup_predecessor=lookup).prepare_received_output(self.accepted)
        self.assertEqual(selection, PrepareReceipt(self.accepted, ("in:wire", "in:inclusion", "proof:0", "proof:1")))
        incoming_check.assert_called_once()
        self.assertEqual(parent_check.call_count, 2)
        left, right = self.parents
        self.assertEqual([call.args[0] for call in lookup.call_args_list], [f"{item.txid()}:0" for item in self.parents])
        self.assertEqual([call.args[2:] for call in verify.call_args_list], [
            (self.base, receipt_claim(self.policy, Outpoint(left.txid_wire(), 0), left.outputs[0])),
            (self.renewal, renewal_claim(policy=self.policy, target=Outpoint(right.txid_wire(), 0), output=right.outputs[0],
                                         renewal_image_id=self.renewal, base_image_id=self.base)),
        ])

    def test_missing_and_substituted_predecessor(self):
        left, right = (f"{item.txid()}:0" for item in self.parents)
        adapter = self.adapter(lookup_predecessor={left: self.predecessors[left]}.get)
        self.assertEqual(adapter.prepare_received_output(self.accepted),
                         MissingReceiptPrerequisite(self.accepted, (f"local:verified-cr04-receipt:{right}",)))
        with patch("lineage_risc0.verify_receipt") as verifier:
            with self.assertRaisesRegex(ValueError, "does not match the expected outpoint"):
                self.adapter(lookup_predecessor=lambda _: self.predecessors[right]).prepare_received_output(self.accepted)
            verifier.assert_not_called()

    def test_checks_local_target_before_resolving_predecessor_receipts(self):
        lookup = Mock()
        with self.assertRaisesRegex(ValueError, "exact accepted CR04 output"):
            self.adapter(lookup_predecessor=lookup).prepare_received_output(replace(self.accepted, output_sha256="0" * 64))
        with self.assertRaisesRegex(ValueError, "not in the locally trusted active chain"):
            source = replace(self.incoming, inclusion={**self.incoming.inclusion, "block_hash": "0" * 64})
            self.adapter(lookup_incoming=lambda _: source, lookup_predecessor=lookup).prepare_received_output(self.accepted)
        lookup.assert_not_called()

    def test_plans_finalized_current_transaction_before_it_is_included(self):
        pending = IncomingReceiptMaterial("in:wire", self.tx.serialize())
        parent_headers = {height: block for height, block in self.headers.items() if height < 12}
        adapter = self.adapter(lookup_incoming=lambda _: pending, headers=parent_headers, trusted_tip_height=11,
                               trusted_tip_hash=parent_headers[11], lookup_input_parent=self.direct.get,
                               chronicle_activation_height=2)
        with (patch("lineage_foundry.validate_spend", return_value={"status": "accepted"}) as validate,
              patch("lineage_risc0.verify_receipt", side_effect=self.checked_fixture) as verify):
            selection = adapter.prepare_received_output(self.accepted)
        self.assertEqual(selection, PrepareReceipt(self.accepted, ("in:wire", "proof:0", "proof:1")))
        self.assertEqual(verify.call_count, 2)
        request = validate.call_args.args[0]
        self.assertEqual(request["transaction_hex"], self.tx.serialize().hex())
        self.assertEqual(request["parents"], [self.direct[item.txid][0].hex() for item in self.tx.inputs])
        self.assertEqual((request["spend_height"], request["activation_height"], request["utxo_heights"]),
                         (12, 2, [10, 11, 9, 8]))

    def test_pending_current_inclusion_requires_exact_wire_and_output(self):
        lookup = Mock()
        pending = IncomingReceiptMaterial("in:wire", self.tx.with_script(0, b"\x51").serialize())
        with self.assertRaisesRegex(ValueError, "does not match the expected outpoint"):
            self.adapter(lookup_incoming=lambda _: pending, lookup_predecessor=lookup).prepare_received_output(self.accepted)
        pending = replace(pending, raw_tx=self.tx.serialize())
        with self.assertRaisesRegex(ValueError, "exact accepted CR04 output"):
            self.adapter(lookup_incoming=lambda _: pending, lookup_predecessor=lookup).prepare_received_output(
                replace(self.accepted, output_sha256="0" * 64),
            )
        lookup.assert_not_called()

    def test_pending_input_checks_fail_closed_before_proof_verification(self):
        pending = IncomingReceiptMaterial("in:wire", self.tx.serialize())
        lookup = Mock(side_effect=self.predecessors.get)
        common = {"lookup_incoming": lambda _: pending, "lookup_predecessor": lookup}
        sponsor = self.tx.inputs[-2].txid
        with patch("lineage_foundry.validate_spend") as validate:
            plan = self.adapter(**common).prepare_received_output(self.accepted)
            self.assertEqual(plan, MissingReceiptPrerequisite(self.accepted, ("local:cr04-full-input-verification",)))
            missing = dict(self.direct)
            del missing[sponsor]
            adapter = self.adapter(**common, lookup_input_parent=missing.get, chronicle_activation_height=2)
            self.assertEqual(adapter.prepare_received_output(self.accepted), MissingReceiptPrerequisite(
                self.accepted, (f"local:cr04-input-parent:{sponsor[::-1].hex()}",),
            ))
            mismatched = {**self.direct, sponsor: self.direct[self.tx.inputs[-1].txid]}
            adapter = self.adapter(**common, lookup_input_parent=mismatched.get, chronicle_activation_height=2)
            with self.assertRaisesRegex(ValueError, "differs from the actual transaction outpoint"):
                adapter.prepare_received_output(self.accepted)
            validate.assert_not_called()
            validate.return_value = {"status": "rejected", "diagnostic": "input Script rejected"}
            adapter = self.adapter(**common, lookup_input_parent=self.direct.get, chronicle_activation_height=2)
            with self.assertRaisesRegex(ValueError, "pending input validation rejected"):
                adapter.prepare_received_output(self.accepted)
        lookup.assert_not_called()

    def test_inclusion_pair_and_verified_packets_require_their_record(self):
        for ref, inclusion in ((None, self.incoming.inclusion), ("in:inclusion", None)):
            with self.subTest(reference=ref), self.assertRaisesRegex(ValueError, "both a local reference"):
                IncomingReceiptMaterial("in:wire", self.tx.serialize(), ref, inclusion)
        with self.assertRaisesRegex(ValueError, "an inclusion record"):
            encode_receipt_packet(self.tx.serialize(), None, b"fixture:current", renewed=True)

        without_inclusion = json.dumps({"transaction": self.tx.serialize().hex(), "proof": b"fixture".hex(),
                                        "renewed": True}).encode()
        adapter = self.adapter(lookup_predecessor=lambda _: ("parent", without_inclusion))
        with patch("lineage_risc0.verify_receipt") as verify:
            with self.assertRaisesRegex(ValueError, "requires an inclusion record"):
                adapter.prepare_received_output(self.accepted)
            with self.assertRaisesRegex(ValueError, "requires an inclusion record"):
                adapter.dispatch("verify", "validate", {"network": "regtest", "outpoint": self.accepted.outpoint,
                                                        "packet": without_inclusion})
        verify.assert_not_called()

    def test_rechecks_cached_proof_without_requesting_other_material(self):
        packet = encode_receipt_packet(self.tx.serialize(), self.incoming.inclusion, b"fixture:current", renewed=True)
        fetch = Mock()
        with patch("lineage_risc0.verify_receipt", side_effect=self.checked_fixture) as verify:
            adapter = self.adapter(lookup_receipt=lambda _: ("cached", packet), lookup_incoming=fetch, lookup_predecessor=fetch)
            self.assertEqual(adapter.prepare_received_output(self.accepted), ReuseVerifiedReceipt(self.accepted, "cached"))
        fetch.assert_not_called()
        verify.assert_called_once()

    def test_wrong_cached_output_digest_rejects_before_native_proof_verification(self):
        packet = encode_receipt_packet(self.tx.serialize(), self.incoming.inclusion, b"fixture:current", renewed=True)
        adapter = self.adapter(lookup_receipt=lambda _: ("cached", packet))
        target = replace(self.accepted, output_sha256="0" * 64)
        with patch("lineage_risc0.verify_receipt") as verify:
            with self.assertRaisesRegex(ValueError, "exact accepted output"):
                adapter.prepare_received_output(target)
        verify.assert_not_called()

    def test_local_verifier_bytes_are_rechecked_after_success(self):
        packet = encode_receipt_packet(self.tx.serialize(), self.incoming.inclusion, b"fixture:current", renewed=True)
        request = {"network": "regtest", "outpoint": self.accepted.outpoint, "packet": packet}
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "verifier"
            path.write_bytes(b"fixture:old")
            path.chmod(0o700)
            verifier = Risc0Verifier(path)
            pin = receipt_pin(self.policy, verifier, base_image_id=self.base, renewal_image_id=self.renewal)
            adapter = self.adapter(approved=pin, verifier=verifier)
            with patch("lineage_risc0.verify_receipt", side_effect=self.checked_fixture) as verify:
                self.assertEqual(adapter.dispatch("verify", "validate", request).provenance, "proof")
                path.write_bytes(b"fixture:new")
                with self.assertRaisesRegex(ValueError, "checkpoint verifier differs"):
                    adapter.dispatch("verify", "validate", request)
                verify.assert_called_once()


if __name__ == "__main__":
    unittest.main()
