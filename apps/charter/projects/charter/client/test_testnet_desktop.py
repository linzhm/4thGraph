"""Exercise the Desktop preview, app callbacks and wallet projection without external calls."""

from contextlib import redirect_stdout
from dataclasses import replace
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from charter_two_slot_case import OUTPOINT, OUTPUT_SHA256, TWO_SLOT_PIN
from foundry_desktop import NetworkProfile, construct_unsigned, deliver
from managed_issuance import p2pkh
from shared.token_activity import WalletOutput, transaction_activity
from shared.token_foundry import Inclusion, ReceiptEvidence
from shared.transaction import Input, Output, Transaction
from spv_token_cli import main
from testnet_desktop import inspect_snapshot, preview, preview_setup


ARCHIVE = Path(__file__).resolve().parents[1] / "fixtures/two-slot-lifecycle-regtest"
PUBLIC = "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"


class DesktopSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.coin = Output(10_000, p2pkh(bytes.fromhex(PUBLIC)))
        parent = Transaction((Input(b"\x32" * 32, 0),), (self.coin,))
        self.raw = parent.serialize()
        self.outpoint = f"{parent.txid()}:0"
        self.row = {"outpoint": f"{parent.txid()}.0", "satoshis": self.coin.value,
                    "lockingScript": self.coin.script.hex(), "spendable": True}
        self.snapshot = {"getNetwork": {"network": "testnet"}, "isAuthenticated": {"authenticated": True},
                         "getVersion": {"version": "inert"},
                         "listOutputs": {"0": {"totalOutputs": 1, "outputs": [self.row]}}}

    def inspect(self):
        return inspect_snapshot(self.snapshot, self.outpoint, self.raw)

    def test_cli_reports_exact_output_and_attributes_wallet_claim(self):
        with TemporaryDirectory() as temp:
            snapshot = Path(temp) / "desktop.json"
            parent = Path(temp) / "parent.hex"
            snapshot.write_text(json.dumps(self.snapshot), encoding="utf-8")
            parent.write_text(self.raw.hex() + "\n", encoding="ascii")
            args = ["spv-token", "testnet-desktop", "inspect", "--snapshot", str(snapshot),
                    "--parent-hex", str(parent), "--outpoint", self.outpoint]
            stdout = StringIO()
            with patch("sys.argv", args), redirect_stdout(stdout), patch(
                    "testnet_desktop.DesktopWallet", side_effect=AssertionError("no wallet transport")):
                self.assertEqual(main(Path(temp)), 0)
        self.assertEqual(json.loads(stdout.getvalue()), {
            "schema": "foundry.charter-desktop-inspect/1",
            "wallet_evidence": "saved-wallet-snapshot", "wallet_network": "testnet", "wallet_version": "inert",
            "wallet_reports_spendable": True, "chain_inclusion": "unchecked", "current_spend": "unknown",
            "funding": {"outpoint": self.outpoint, "satoshis": self.coin.value,
                        "locking_script": self.coin.script.hex(), "parent_sha256": sha256(self.raw).hexdigest(),
                        "output_sha256": sha256(self.coin.serialize()).hexdigest()},
        })

    def test_rejects_mainnet_or_unsuccessful_snapshot_read(self):
        self.snapshot["getNetwork"] = {"network": "mainnet"}
        with self.assertRaisesRegex(ValueError, "BSV Testnet"):
            self.inspect()
        self.snapshot["getNetwork"] = {"network": "testnet"}
        self.snapshot["isAuthenticated"] = {"authenticated": True, "isError": True}
        with self.assertRaisesRegex(ValueError, "successful isAuthenticated"):
            self.inspect()

    def test_rejects_different_vout_or_parent(self):
        for outpoint in (self.outpoint[:-1] + "1", "00" * 32 + ":0"):
            with self.subTest(outpoint=outpoint), self.assertRaisesRegex(ValueError, "parent transaction"):
                inspect_snapshot(self.snapshot, outpoint, self.raw)

    def test_rejects_a_mismatching_wallet_row(self):
        for field, value, error in (("satoshis", 9999, "amount or lock differs"),
                                    ("lockingScript", "00", "amount or lock differs"),
                                    ("spendable", False, "spendable")):
            with self.subTest(field=field):
                before, self.row[field] = self.row[field], value
                with self.assertRaisesRegex(ValueError, error):
                    self.inspect()
                self.row[field] = before

    def test_uses_list_outputs_offset_and_reports_a_missing_page(self):
        pages = self.snapshot["listOutputs"]
        pages["0"] = {"totalOutputs": 2, "outputs": [{"outpoint": "00" * 32 + ".0"}]}
        with self.assertRaisesRegex(ValueError, "missing offset 1"):
            self.inspect()
        pages["1"] = {"totalOutputs": 2, "outputs": [self.row]}
        self.assertEqual(self.inspect()["funding"]["outpoint"], self.outpoint)


class DesktopSetupPreviewTests(unittest.TestCase):
    def setUp(self):
        self.source_lock = p2pkh(bytes.fromhex(PUBLIC))
        self.capital_key = "03" + PUBLIC[2:]
        self.parent = Transaction((Input(b"\x47" * 32, 0),), (Output(20_000, self.source_lock),))
        profile = {"id": "demo-70-issued-proof-managed-p2pkh-budget-v1", "approval": "test-only",
                   "previous_satoshis": 3_000, "proof_funding_satoshis": 200_000}
        paths = ("first-payment", "freeze-carol", "unfreeze-carol", "restored-holder-transfer")
        self.measured = {
            "profile": profile,
            "profile_sha256": sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
            "chain_inclusion": "isolated-regtest-confirmed",
            "operator_operations": {path: {} for path in paths},
            "node": {"transactions": {
                "setup": {"bytes": 500}, "issuance-anchor": {"bytes": 100},
                "genesis-right": {"bytes": 200}, "authorized-mint": {"bytes": 300},
                **{f"proof-funding-{i + 1}": {"bytes": 400} for i in range(len(paths))},
                **{path: {"bytes": 500, "fee_satoshis": 200_100} for path in paths},
            }},
        }

    def prepare(self, *, max_budget=8_500, margin=100):
        return preview_setup(f"{self.parent.txid()}:0", self.parent.serialize(), self.capital_key, self.measured,
                             rate=1_000, margin=margin, max_budget=max_budget)

    def test_cli_preserves_budget_allocation_order_and_exact_parent(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            measurements, parent, report = (folder / filename for filename in ("budget.json", "parent.hex", "out.json"))
            measurements.write_text(json.dumps(self.measured), encoding="utf-8")
            parent.write_text(self.parent.serialize().hex(), encoding="ascii")
            args = ["spv-token", "testnet-desktop", "prepare-setup", "--outpoint", f"{self.parent.txid()}:0",
                    "--parent-hex", str(parent), "--measurements", str(measurements), "--output", str(report),
                    "--capital-public-key", self.capital_key, "--satoshis-per-kb", "1000",
                    "--size-margin-bytes", "100", "--max-budget-satoshis", "8500"]
            with patch("sys.argv", args), patch("testnet_desktop.DesktopWallet",
                                                side_effect=AssertionError("no wallet transport")):
                self.assertEqual(main(folder), 0)
            result = json.loads(report.read_text(encoding="utf-8"))

        candidate = Transaction.parse(bytes.fromhex(result["unsigned_transaction"]))
        capital_lock = p2pkh(bytes.fromhex(self.capital_key))
        marker = b"SPV Token Demo-70 managed testnet"
        self.assertEqual(candidate.inputs, (Input(self.parent.txid_wire(), 0),))
        self.assertEqual(candidate.outputs, (Output(3900, capital_lock), *((Output(1000, capital_lock),) * 4),
                                             Output(11_500, self.source_lock),
                                             Output(0, b"\x00\x6a" + bytes([len(marker)]) + marker)))
        self.assertEqual([out["role"] for out in result["outputs"]], [
            "anchor-capital", "verifier-capital-1", "verifier-capital-2",
            "verifier-capital-3", "verifier-capital-4", "wallet-reserve", "marker",
        ])
        self.assertEqual([out["vout"] for out in result["outputs"]], list(range(7)))
        self.assertEqual(result["debit_satoshis"], 8500)
        self.assertEqual(result["fee_satoshis"], 600)
        self.assertEqual(self.parent.outputs[0].value - sum(o.value for o in candidate.outputs), 600)
        self.assertEqual(result["max_signed_bytes"], len(candidate.with_script(0, bytes(140)).serialize()))
        self.assertEqual((result["chain_inclusion"], result["current_spend"]), ("unchecked", "unknown"))

    def test_rejects_above_cap_and_requires_positive_reserve(self):
        with self.assertRaisesRegex(ValueError, "exceed the explicit budget"):
            self.prepare(max_budget=8_499)
        self.parent = replace(self.parent, outputs=(Output(8500, self.source_lock),))
        with self.assertRaisesRegex(ValueError, "positive reserve"):
            self.prepare()

    def test_rejects_fee_below_candidate_size_estimate(self):
        self.measured["node"]["transactions"]["setup"]["bytes"] = 1
        with self.assertRaisesRegex(ValueError, "increase the byte margin"):
            self.prepare(margin=0)

    def test_rejects_invalid_capital_key(self):
        self.capital_key = "04" + PUBLIC[2:]
        with self.assertRaisesRegex(ValueError, "expected compressed secp256k1 public key"):
            self.prepare()

    def test_rejects_wrong_parent_and_modified_measurement_profile(self):
        with self.assertRaisesRegex(ValueError, "parent transaction"):
            preview_setup("00" * 32 + ":0", self.parent.serialize(), self.capital_key, self.measured,
                          rate=1000, margin=100, max_budget=8500)
        self.measured["profile"]["previous_satoshis"] += 1
        with self.assertRaisesRegex(ValueError, "mined managed P2PKH budgeted Demo-70 report"):
            self.prepare()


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
