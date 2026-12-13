"""Check witness mutations against an archived real Groth16 payment."""

import json
import lzma
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.bsv.script import script_operations
from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Outpoint, Transaction

from contract import SettlementPolicy
from settlement_receipt import SettlementVerifier, main, make_receipt, parse_outpoint


class SettlementReceiptTest(unittest.TestCase):
    def test_cr02_cli_checks_the_approved_token_script_code(self):
        archive = Path(__file__).resolve().parents[2] / "versions/v0.1.1"
        profile = json.loads((archive / "settlement-profile.json").read_bytes())
        profile["token_script_code_sha256"] = "00" * 32
        with TemporaryDirectory() as temporary:
            profile_path = Path(temporary) / "settlement-profile.json"
            profile_path.write_text(json.dumps(profile), encoding="utf-8")
            argv = ["settlement_receipt.py", "unused-receipt.json", "--profile", str(profile_path),
                    "--vk", "unused-vk.json", "--snarkjs", "unused-snarkjs", "--expected-outpoint", "00" * 32 + ":0",
                    "--expected-sats", "10000", "--expected-owner", "02" + "00" * 32]
            with patch("sys.argv", argv), self.assertRaisesRegex(ValueError, "local contract build differs"):
                main()

    def test_receipt_requires_the_actual_companion_witness(self):
        archive = Path(__file__).resolve().parents[2] / "versions/v0.1.1"
        profile = json.loads((archive / "settlement-profile.json").read_bytes())
        report = json.loads((archive / "regtest.json").read_bytes())
        proofs = json.loads((archive / "proofs.json").read_bytes())
        with lzma.open(archive / "transactions.json.xz", "rt", encoding="utf-8") as raw:
            transactions = json.load(raw)

        def transaction(case):
            txid = report["cases"][case]["txid"]
            return Transaction.parse(bytes.fromhex(transactions[txid]))

        policy = SettlementPolicy(parse_outpoint(profile["issuance_anchor"]), bytes.fromhex(profile["policy_sha256"]),
                                  bytes.fromhex(profile["companion_script_field_sha256"]))
        receiver = SettlementVerifier(policy, bytes.fromhex(profile["companion_script_code"]),
                                      archive / "test-only-vk.json", profile["verification_key_sha256"],
                                      Path("unused-snarkjs"))
        tx = transaction("respend")
        companion = UTXO(transaction("prepare-respend"), 0)
        owner = bytes.fromhex(report["settlement_receipts"]["respend-0"]["owner_key"])
        signature, view, _ = script_operations(tx.inputs[-1].script)
        _, _, old_proof_packet = script_operations(transaction("payment").inputs[-1].script)
        cases = (
            (tx.with_script(0, b""), "unsigned input"),
            (tx.with_script(2, b""), "unsigned input"),
            (tx.with_script(2, signature + view + old_proof_packet), "companion witness did not verify"),
        )
        for altered, failure in cases:
            with self.subTest(failure=failure), self.assertRaisesRegex(ValueError, failure):
                receiver.verify(make_receipt(altered, 0, companion, proofs["respend"]),
                                expected_outpoint=Outpoint(altered.txid_wire(), 0),
                                expected_sats=10_000, expected_owner=owner)
