"""Exercise the Desktop preview, app callbacks and wallet projection without external calls."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import unittest

from charter_two_slot_case import OUTPOINT, OUTPUT_SHA256, TWO_SLOT_PIN
from foundry_desktop import NetworkProfile, construct_unsigned, deliver
from managed_issuance import p2pkh
from shared.token_activity import WalletOutput, transaction_activity
from shared.token_foundry import Inclusion, ReceiptEvidence
from shared.transaction import Input, Output, Transaction
from testnet_desktop import preview


ARCHIVE = Path(__file__).resolve().parents[1] / "fixtures/two-slot-lifecycle-regtest"
PUBLIC = "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.lock = p2pkh(bytes.fromhex(PUBLIC))
        self.parent = Transaction((Input(b"\x54" * 32, 0),), (Output(10_000, self.lock),))
        self.calls = []
        self.testnet = NetworkProfile("testnet", TWO_SLOT_PIN, "99" * 32 + ":0")
        self.coin = {"outpoint": f"{self.parent.txid()}.0", "satoshis": 10_000,
                     "lockingScript": self.lock.hex(), "spendable": True}
        self.replies = {"getNetwork": {"network": "testnet"}, "isAuthenticated": {"authenticated": True},
                        "getVersion": {"version": "inert"}, "getPublicKey": {"publicKey": PUBLIC},
                        "listOutputs": {"totalOutputs": 1, "outputs": [self.coin]}}

    def read(self, method, args=None):
        self.calls.append(method)
        value = self.replies[method]
        if isinstance(value, Exception):
            raise value
        return value

    def preview(self, max_budget=2_100):
        return preview(self.read, f"{self.parent.txid()}:0", self.parent.serialize(), ARCHIVE,
                       capital=2_000, fee=100, max_budget=max_budget, source="offline-fixture")

    def test_wrong_network_stops_at_network_check(self):
        self.replies["getNetwork"]["network"] = "mainnet"
        with self.assertRaisesRegex(ValueError, "switch BSV Desktop"):
            self.preview()
        self.assertEqual(self.calls, ["getNetwork"])

    def test_read_refusal_does_not_request_key(self):
        self.replies["listOutputs"] = ValueError("wallet refused permission")
        with self.assertRaisesRegex(ValueError, "refused permission"):
            self.preview()
        self.assertNotIn("getPublicKey", self.calls)

    def test_output_amount_lock_and_budget_are_bound(self):
        for field, value in (("satoshis", 9999), ("lockingScript", "00")):
            with self.subTest(field=field):
                before, self.coin[field] = self.coin[field], value
                with self.assertRaisesRegex(ValueError, "amount or lock differs"):
                    self.preview()
                self.coin[field] = before
        self.calls.clear()
        with self.assertRaisesRegex(ValueError, "exceeds the explicit budget"):
            self.preview(max_budget=2_099)
        self.assertEqual(self.calls, [])

    def test_preview_preserves_output_bytes_and_separate_receipt_status(self):
        result = self.preview()
        staged = Transaction.parse(bytes.fromhex(result["unsigned_staging"]["transaction_hex"]))
        self.assertEqual(staged.inputs, (Input(self.parent.txid_wire(), 0),))
        self.assertEqual(staged.outputs, (Output(2_000, self.lock), Output(7_900, self.lock)))
        reference = result["charter_reference"]
        self.assertEqual((reference["outpoint"], reference["output_sha256"]), (OUTPOINT, OUTPUT_SHA256))
        self.assertEqual((reference["build_lock"], reference["recognize"]), ("Built", "Match"))
        self.assertEqual((result["authorization"], result["testnet_receipt"]), ("not_requested", "not_verified"))

    def test_cancel_prevents_assembly_verification_and_publication(self):
        tx = Transaction((Input(self.parent.txid_wire(), 0),), (Output(9_900, self.lock),))
        result = deliver(tx, config=self.testnet, funding_vin=0, receipt_vout=0,
                         funding_parent_raw=self.parent.serialize(),
                         desktop_read=self.read, approve_desktop=lambda *_: None,
                         assemble_charter=self.fail, verify_charter=self.fail, publish_testnet=self.fail)
        self.assertEqual(result, {"desktop_approval": "declined", "publication": "not_run"})

    def test_inert_delivery_binds_publisher_to_exact_transaction(self):
        candidate = Transaction((Input(self.parent.txid_wire(), 0),), (Output(9_900, self.lock),))
        final = candidate.with_script(0, b"inert")
        args = dict(config=self.testnet, funding_vin=0, receipt_vout=0,
                    funding_parent_raw=self.parent.serialize(),
                    desktop_read=self.read, approve_desktop=lambda *_: b"inert",
                    assemble_charter=lambda *_: final.serialize(),
                    verify_charter=lambda config, tx, vout: (config, tx, vout) == (self.testnet, final, 0))
        result = deliver(candidate, **args, publish_testnet=lambda raw: Transaction.parse(raw).txid())
        self.assertEqual(result["txid"], final.txid())
        self.assertEqual(result["profile_sha256"], TWO_SLOT_PIN.profile_sha256)
        self.assertEqual(result["explorer_url"], f"https://test.whatsonchain.com/tx/{final.txid()}")
        self.assertEqual(result["inclusion"], "unknown")
        with self.assertRaisesRegex(ValueError, "exact transaction ID"):
            deliver(candidate, **args, publish_testnet=lambda _: "44" * 32)
        changed = Transaction(final.inputs, (Output(9_899, self.lock),))
        with self.assertRaisesRegex(ValueError, "approved candidate"):
            deliver(candidate, **{**args, "assemble_charter": lambda *_: changed.serialize()}, publish_testnet=self.fail)

    def test_explicit_network_construction_and_mainnet_delivery_refusal(self):
        mainnet = NetworkProfile("mainnet", replace(TWO_SLOT_PIN, profile_sha256="ab" * 32), "88" * 32 + ":0")
        profiles = {"testnet": self.testnet, "mainnet": mainnet}
        candidate = Transaction((Input(self.parent.txid_wire(), 0),), (Output(9_900, self.lock),))
        self.assertEqual(construct_unsigned("testnet", profiles, desktop_read=self.read, construct=lambda _: candidate),
                         (self.testnet, candidate))
        with self.assertRaisesRegex(ValueError, "no approved Charter mainnet profile"):
            construct_unsigned("mainnet", {"testnet": self.testnet}, desktop_read=self.fail, construct=self.fail)
        with self.assertRaisesRegex(ValueError, "independently approved Mainnet"):
            construct_unsigned("mainnet", {"testnet": self.testnet, "mainnet": replace(mainnet, pin=TWO_SLOT_PIN)},
                               desktop_read=self.fail, construct=self.fail)
        with self.assertRaisesRegex(ValueError, "switch BSV Desktop"):
            construct_unsigned("mainnet", profiles, desktop_read=self.read, construct=self.fail)
        self.replies["getNetwork"]["network"] = "mainnet"
        config, result = construct_unsigned("mainnet", profiles, desktop_read=self.read, construct=lambda _: candidate)
        self.assertEqual((config, result), (mainnet, candidate))
        self.assertEqual(config.explorer, "https://whatsonchain.com/tx/")
        with self.assertRaisesRegex(ValueError, "only authorizes Testnet"):
            deliver(result, config=config, funding_vin=0, receipt_vout=0, funding_parent_raw=b"",
                    desktop_read=self.fail, approve_desktop=self.fail, assemble_charter=self.fail,
                    verify_charter=self.fail, publish_testnet=self.fail)

    def test_wallet_activity_keeps_units_fee_semantics_and_inclusion_separate(self):
        tx = Transaction((Input(self.parent.txid_wire(), 0),), (Output(5_000, b""), Output(4_900, self.lock)))
        points = {f"{self.parent.txid()}:0": 100}
        outputs = {index: WalletOutput(sha256(output.serialize()).hexdigest(), *units)
                   for index, (output, units) in enumerate(zip(tx.outputs, ((0, 0, 70, 0), (30, 0, 0, 30)), strict=True))}
        report = transaction_activity(tx, asset_id="inert-charter", wallet_inputs=points, wallet_outputs=outputs,
                                      visible_parents={self.parent.txid(): self.parent})
        self.assertEqual((report["received_units"], report["sent_units"], report["change_units"], report["net_units"]),
                         (0, 70, 30, -70))
        self.assertEqual((report["txid"], report["bsv_fee_satoshis"]), (tx.txid(), 100))
        self.assertIsNone(report["semantics"])
        self.assertIsNone(report["inclusion"])
        incomplete = transaction_activity(tx, asset_id="inert-charter", wallet_inputs={}, wallet_outputs={1: outputs[1]})
        self.assertIsNone(incomplete["net_units"])
        self.assertIsNone(incomplete["sent_units"])
        self.assertIsNone(incomplete["bsv_fee_satoshis"])
        receipt = ReceiptEvidence(f"{tx.txid()}:1", provenance="proof", inclusion=Inclusion("inert", 2))
        with_receipt = transaction_activity(tx, asset_id="inert-charter", wallet_inputs=points,
                                            wallet_outputs=outputs, receipt=receipt)
        self.assertEqual(with_receipt["semantics"], "proof")
        self.assertEqual(with_receipt["inclusion"]["confirmations"], 2)
        with self.assertRaisesRegex(ValueError, "serialized transaction output"):
            transaction_activity(tx, asset_id="inert-charter", wallet_inputs=points, wallet_outputs={0: outputs[1]})
        with self.assertRaisesRegex(ValueError, "receipt evidence refers to another"):
            transaction_activity(self.parent, asset_id="inert-charter", wallet_inputs={}, wallet_outputs={},
                                 receipt=receipt)


if __name__ == "__main__":
    unittest.main()
