"""Exercise the renewal wire over real finalized ColorRoot transactions."""

from dataclasses import replace
from hashlib import sha256
import json
import lzma
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.bsv.transaction import Outpoint, Transaction, hash256

from contract import script_code, token_output
from lineage import load_policy, receipt_claim
from lineage_renewal import (
    BASE, RECURSIVE, ParentReceipt, ParentReceiptClaim, encode_renewal_witness, predecessor_claims,
    prove_renewed_receipt, renewal_claim,
)


ARCHIVES = Path(__file__).resolve().parents[2] / "versions"
DEMO = ARCHIVES / "v0.1.1"
LEGACY = ARCHIVES / "v0.1.2"


def _field(raw):
    return len(raw).to_bytes(4, "little") + raw


def _point(point):
    return point.txid + point.vout.to_bytes(4, "little")


class RenewalWireTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = load_policy(DEMO / "settlement-profile.json")
        cls.base = bytes.fromhex(json.loads((LEGACY / "lineage-profile.json").read_bytes())["guest_image_id"])
        cls.renewal = sha256(b"test-only renewal image ID").digest()
        cls.issuance = json.loads((LEGACY / "lineage-evidence.json").read_bytes())["issuance"]
        report = json.loads((DEMO / "regtest.json").read_bytes())
        with lzma.open(DEMO / "transactions.json.xz", "rt", encoding="utf-8") as source:
            raw = json.load(source)
        cls.cases = {name: Transaction.parse(bytes.fromhex(raw[report["cases"][name]["txid"]]))
                     for name in ("issuance", "payment", "left", "right", "merge")}

    def encode(self, tx, parents, *, vout=0):
        target = Outpoint(tx.txid_wire(), vout)
        return encode_renewal_witness(policy=self.policy, target=target, transaction=tx, parents=parents,
                                      renewal_image_id=self.renewal, base_image_id=self.base)

    def test_first_hop_wire_and_archived_issuance_assumption(self):
        issuance, tx = self.cases["issuance"], self.cases["payment"]
        ancestor = ParentReceiptClaim(BASE, Outpoint(issuance.txid_wire(), 0), issuance.outputs[0])
        target = Outpoint(tx.txid_wire(), 0)
        claims = predecessor_claims(policy=self.policy, parents=(ancestor,), renewal_image_id=self.renewal,
                                    base_image_id=self.base)
        legacy_journal = bytes.fromhex(self.issuance["recipient"]["journal"])
        self.assertEqual(claims, ((self.base, legacy_journal),))
        owner = bytes.fromhex(self.issuance["recipient"]["owner_key"])
        body = (b"ColorRoot/renewal-witness/v1\0" + self.renewal + self.base + self.policy.identity()
                + _point(target) + _field(script_code()) + _field(tx.serialize())
                + b"\x00" + (10_000).to_bytes(8, "little") + owner)
        encoded = self.encode(tx, (ancestor,))
        self.assertEqual(encoded, _field(body))
        self.assertNotIn(issuance.serialize(), encoded)
        claim = receipt_claim(self.policy, target, tx.outputs[0])
        self.assertEqual(renewal_claim(policy=self.policy, target=target, output=tx.outputs[0],
                                       renewal_image_id=self.renewal, base_image_id=self.base),
                         hash256(b"ColorRoot/renewed-lineage/v1\0" + self.renewal + self.base + claim))

    def test_merge_binds_all_predecessor_slots_and_receipt_kinds(self):
        left, right, merge = (self.cases[name] for name in ("left", "right", "merge"))
        parents = (ParentReceiptClaim(RECURSIVE, Outpoint(left.txid_wire(), 0), left.outputs[0]),
                   ParentReceiptClaim(BASE, Outpoint(right.txid_wire(), 0), right.outputs[0]))
        required = predecessor_claims(policy=self.policy, parents=parents, renewal_image_id=self.renewal,
                                      base_image_id=self.base)
        left_digest, right_digest = (receipt_claim(self.policy, parent.outpoint, parent.output) for parent in parents)
        recursive_left = hash256(b"ColorRoot/renewed-lineage/v1\0" + self.renewal + self.base + left_digest)
        self.assertEqual(required, ((self.renewal, recursive_left), (self.base, right_digest)))
        encoded = self.encode(merge, parents)
        self.assertTrue(encoded.endswith(
            b"\x01" + (4_000).to_bytes(8, "little") + left.outputs[0].script[105:138]
            + b"\x00" + (6_000).to_bytes(8, "little") + right.outputs[0].script[105:138]
        ))
        with self.assertRaisesRegex(ValueError, "outpoints in vin order"):
            self.encode(merge, parents[::-1])
        with self.assertRaisesRegex(ValueError, "outpoints in vin order"):
            self.encode(merge, parents[:1])

    def test_invalid_target_ancestors_or_amounts_fail_early(self):
        issuance, tx = self.cases["issuance"], self.cases["payment"]
        parent = ParentReceiptClaim(BASE, Outpoint(issuance.txid_wire(), 0), issuance.outputs[0])
        with self.assertRaisesRegex(ValueError, "colored output"):
            self.encode(tx, (parent,), vout=1)
        with self.assertRaisesRegex(ValueError, "outpoints in vin order"):
            self.encode(tx, (replace(parent, outpoint=Outpoint(issuance.txid_wire(), 1)),))
        with self.assertRaisesRegex(ValueError, "does not conserve"):
            self.encode(tx, (replace(parent, output=replace(parent.output, value=9_999)),))
        with self.assertRaisesRegex(ValueError, "distinct finalized"):
            self.encode(tx.with_script(0, b""), (parent,))
        with self.assertRaisesRegex(ValueError, "does not match"):
            encode_renewal_witness(policy=self.policy, target=Outpoint(issuance.txid_wire(), 0), transaction=tx,
                                   parents=(parent,), renewal_image_id=self.renewal, base_image_id=self.base)
        with self.assertRaisesRegex(ValueError, "IDs must differ"):
            encode_renewal_witness(policy=self.policy, target=Outpoint(tx.txid_wire(), 0), transaction=tx,
                                   parents=(parent,), renewal_image_id=self.base, base_image_id=self.base)

    def test_replacement_holder_requires_a_different_exact_receipt(self):
        issuance, tx = self.cases["issuance"], self.cases["payment"]
        expected = bytes.fromhex(self.issuance["recipient"]["journal"])
        another_holder = tx.outputs[0].script[105:138]
        substitute = token_output(self.policy, another_holder, issuance.outputs[0].value)
        parent = ParentReceiptClaim(BASE, Outpoint(issuance.txid_wire(), 0), substitute)
        (image, claimed), = predecessor_claims(policy=self.policy, parents=(parent,), renewal_image_id=self.renewal,
                                               base_image_id=self.base)
        self.assertEqual(image, self.base)
        self.assertNotEqual(claimed, expected)

    def test_failed_or_concurrent_renewal_does_not_replace_a_receipt(self):
        issuance, tx = self.cases["issuance"], self.cases["payment"]
        parent = ParentReceiptClaim(BASE, Outpoint(issuance.txid_wire(), 0), issuance.outputs[0])
        with TemporaryDirectory() as directory:
            scratch = Path(directory)
            parent_path = scratch / "parent.receipt"
            parent_path.write_bytes(b"parent receipt fixture")
            destination = scratch / "successor.receipt"
            options = dict(transaction=tx, target=Outpoint(tx.txid_wire(), 0), policy=self.policy,
                           parents=(ParentReceipt(parent, parent_path),), renewal_image_id=self.renewal,
                           base_image_id=self.base, renewal_host=parent_path, r0vm=parent_path,
                           renewal_image=parent_path, destination=destination)

            def fail(command, **_):
                command[7].write_bytes(b"unfinished proof")
                return CompletedProcess(command, 1, "", "test failure")

            def race(command, **_):
                command[7].write_bytes(b"new receipt")
                destination.write_bytes(b"concurrent receipt")
                report = dict(status="proved_and_verified", image_id=self.renewal.hex(),
                              journal=command[5].read_bytes().hex(), successor_receipt_bytes=11)
                return CompletedProcess(command, 0, json.dumps(report), "")

            with patch("lineage_renewal.subprocess.run", side_effect=fail):
                with self.assertRaisesRegex(RuntimeError, "test failure"):
                    prove_renewed_receipt(**options)
                self.assertFalse(destination.exists())
            with patch("lineage_renewal.subprocess.run", side_effect=race) as runner:
                with self.assertRaises(FileExistsError):
                    prove_renewed_receipt(**options)
                with self.assertRaisesRegex(FileExistsError, "already exists"):
                    prove_renewed_receipt(**options)
                runner.assert_called_once()
            self.assertEqual(destination.read_bytes(), b"concurrent receipt")
            self.assertEqual(tuple(scratch.glob("colorroot-renewal-*")), ())


if __name__ == "__main__":
    unittest.main()
