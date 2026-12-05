"""Check relay plans and receiver isolation with the mined ColorRoot lifecycle archive."""

from argparse import Namespace
from contextlib import redirect_stdout
from io import StringIO
import json
import lzma
import os
from pathlib import Path
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.transaction import hash256

from lineage import load_policy, verify_confirmed_receipt
from lineage_relay import _receive, anchored_headers, load_headers, plans, run_relay
from lineage_renewal import renewal_claim


VERSIONS = Path(__file__).resolve().parents[1] / "versions"
ARCHIVE = VERSIONS / "v0.1.1"
BASE_RELEASE = VERSIONS / "v0.1.2"
CHECKPOINT_VERIFY = os.environ.get("CR_CHECKPOINT_VERIFY")
RENEWAL_ID = bytes.fromhex("9022767c511543096f1ecb0948050b33aca5809bedbe5fa0b9c780e86fb899d2")
BRANCH_HEADERS = {
    112: "354ad4653cece16a7412bfedf876cfa0b27e025ae282226a96ae7de4fafeb9b2",
    116: "67a3e4a8e88540e5d49de9b73320cca148df8ef57a2c7a2ef179815dfe798ba6",
    120: "6540a5a0c773cfe2cfc504eef69115541f0683e75b359de21419493a2e105a3b",
    124: "75abdfec78c0ab61eb52e20b472e2cea183602c0e0bf70b1b6d6e939d98f8ba0",
}


class LineageRelayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = load_policy(ARCHIVE / "settlement-profile.json")
        cls.header_pins = load_headers(BASE_RELEASE / "trusted-regtest-headers.json")
        cls.active_headers = cls.header_pins | BRANCH_HEADERS
        cls.base_id = bytes.fromhex(json.loads((BASE_RELEASE / "lineage-profile.json").read_bytes())["guest_image_id"])
        cls.regtest = json.loads((ARCHIVE / "regtest.json").read_bytes())
        with lzma.open(ARCHIVE / "transactions.json.xz", "rt", encoding="utf-8") as source:
            cls.archive_raw = json.load(source)

    def test_uses_both_actual_split_outputs_and_the_ordered_transferred_merge_parents(self):
        sequence = (
            ("issuance", 0, 10_000, ()),
            ("payment", 0, 10_000, ("issuance-0",)),
            ("respend", 0, 10_000, ("payment-0",)),
            ("split", 0, 4_000, ("respend-0",)),
            ("split", 1, 6_000, ("respend-0",)),
            ("left", 0, 4_000, ("split-0",)),
            ("right", 0, 6_000, ("split-1",)),
            ("merge", 0, 10_000, ("left-0", "right-0")),
        )
        relay = plans(ARCHIVE, self.policy, self.active_headers, "merge")
        self.assertEqual(tuple(item.label for item in relay), tuple(f"{name}-{vout}" for name, vout, *_ in sequence))
        by_label = {item.label: item for item in relay}
        outpoints = {item.label: item.outpoint.text() for item in by_label.values()}
        for name, vout, sats, parents in sequence:
            with self.subTest(case=name, vout=vout):
                archived = self.regtest["cases"][name]
                item = by_label[f"{name}-{vout}"]
                self.assertEqual(item.outpoint.text(), f"{archived['txid']}:{vout}")
                self.assertEqual(item.transaction.serialize().hex(), self.archive_raw[archived["txid"]])
                self.assertEqual(item.inclusion, archived["inclusion"])
                self.assertEqual(item.sats, sats)
                self.assertEqual(tuple(point.text() for point in item.parents),
                                 tuple(outpoints[label] for label in parents))
        split_left, split_right = by_label["split-0"], by_label["split-1"]
        self.assertEqual(split_left.outpoint.txid, split_right.outpoint.txid)
        self.assertNotEqual(split_left.owner, split_right.owner)

    def test_through_payment_requires_only_the_headers_in_its_prefix(self):
        active_headers = {height: self.active_headers[height] for height in (104, 108)}
        relay = plans(ARCHIVE, self.policy, active_headers, "payment")
        self.assertEqual(tuple(item.label for item in relay), ("issuance-0", "payment-0"))

    def test_does_not_accept_a_packet_supplied_header_as_local_approval(self):
        active_headers = {height: digest for height, digest in self.active_headers.items() if height != 116}
        with self.assertRaisesRegex(ValueError, "active|trust"):
            plans(ARCHIVE, self.policy, active_headers, "split")

    def test_anchored_headers_reject_an_altered_intermediate_raw_header(self):
        approved = anchored_headers(ARCHIVE, self.header_pins)
        self.assertEqual({height: approved[height] for height in BRANCH_HEADERS}, BRANCH_HEADERS)
        altered = json.loads((ARCHIVE / "regtest.json").read_bytes())
        for case in altered["cases"].values():
            inclusion = case.get("inclusion") or {}
            if inclusion.get("height") == 116:
                header = bytearray.fromhex(inclusion["header"])
                header[-1] ^= 1
                inclusion["header"] = header.hex()
                inclusion["block_hash"] = hash256(header)[::-1].hex()
        with TemporaryDirectory() as directory:
            archive = Path(directory)
            (archive / "regtest.json").write_text(json.dumps(altered), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "height 116 disagrees with the pinned chain"):
                anchored_headers(archive, self.header_pins)

    def test_split_outputs_require_independent_exact_receipt_claims(self):
        branches = {item.label: item for item in plans(ARCHIVE, self.policy, self.active_headers, "split")}
        left, right = branches["split-0"], branches["split-1"]

        def journal(item):
            return renewal_claim(policy=self.policy, target=item.outpoint,
                                 output=item.transaction.outputs[item.outpoint.vout],
                                 renewal_image_id=RENEWAL_ID, base_image_id=self.base_id)

        self.assertNotEqual(journal(left), journal(right))
        for requested, substituted in ((left, right), (right, left)):
            with self.subTest(outpoint=requested.outpoint.text()):
                # A wrong amount or holder fails before a proof verifier is used.
                with self.assertRaisesRegex(ValueError, "amount or owner"):
                    verify_confirmed_receipt(
                        raw_tx=requested.transaction.serialize(), expected=requested.outpoint,
                        expected_sats=substituted.sats, expected_owner=substituted.owner,
                        policy=self.policy, evidence=requested.inclusion, active_header=self.active_headers.get,
                        proof=None, verifier=None, approved_image_id=RENEWAL_ID,
                        approved_base_image_id=self.base_id,
                    )

    def test_planning_rejects_swapped_split_recipients_in_archive_metadata(self):
        altered = json.loads((ARCHIVE / "regtest.json").read_bytes())
        receivers = altered["settlement_receipts"]
        source, target = receivers["split-1"], receivers["split-0"]
        target.update(colored_sats=source["colored_sats"], owner_key=source["owner_key"])
        with TemporaryDirectory() as directory:
            archive = Path(directory)
            copyfile(ARCHIVE / "transactions.json.xz", archive / "transactions.json.xz")
            (archive / "regtest.json").write_text(json.dumps(altered), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "split-0: archived receiver expectation"):
                plans(archive, self.policy, self.active_headers, "split")

    def test_cold_split_packet_passes_the_exact_vout_journal_to_its_verifier(self):
        left, right = plans(ARCHIVE, self.policy, self.active_headers, "split")[-2:]
        with TemporaryDirectory() as directory:
            scratch = Path(directory)
            # Capture the verifier boundary without generating two recursive seals.
            verifier = scratch / "test-only-verifier"
            verifier.write_text(
                f"#!{sys.executable}\n"
                "import pathlib, sys\n"
                "proof = pathlib.Path(sys.argv[1]).read_bytes()\n"
                "if proof != bytes.fromhex(sys.argv[2] + sys.argv[3]):\n"
                "    sys.exit('test-only verifier received different expected statement')\n"
                "print(f'kind=succinct receipt_bytes={len(proof)} native_verify_seconds=0.000000')\n",
                encoding="utf-8",
            )
            verifier.chmod(0o700)
            proof = scratch / "left-only-test-input"
            digest = renewal_claim(policy=self.policy, target=left.outpoint,
                                   output=left.transaction.outputs[left.outpoint.vout],
                                   renewal_image_id=RENEWAL_ID, base_image_id=self.base_id)
            proof.write_bytes(RENEWAL_ID + digest)
            args = Namespace(profile=ARCHIVE / "settlement-profile.json", checkpoint_verify=verifier,
                             base_image_id=self.base_id, renewal_image_id=RENEWAL_ID)
            block_hash = self.active_headers[left.inclusion["height"]]
            recipient, _, _ = _receive(left, proof, args, block_hash)
            self.assertEqual(recipient["journal"], digest.hex())
            with self.assertRaisesRegex(ValueError, "(?s)split-1: recipient rejected.*different expected statement"):
                _receive(right, proof, args, block_hash)

    def test_planning_checks_the_raw_transaction_against_its_archive_id(self):
        payment_id = self.regtest["cases"]["payment"]["txid"]
        respend_id = self.regtest["cases"]["respend"]["txid"]
        altered = {**self.archive_raw, payment_id: self.archive_raw[respend_id]}
        with TemporaryDirectory() as directory:
            archive = Path(directory)
            copyfile(ARCHIVE / "regtest.json", archive / "regtest.json")
            (archive / "transactions.json").write_text(json.dumps(altered), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "payment: case references a different transaction"):
                plans(archive, self.policy, self.active_headers, "payment")


@unittest.skipUnless(CHECKPOINT_VERIFY, "requires the pinned SPV Token checkpoint-verify binary")
class LineageRelayResumeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed = BASE_RELEASE / "issuance-receipt.bin.xz"
        cls.native_receipt = lzma.decompress(cls.seed.read_bytes())
        cls.base_id = bytes.fromhex(json.loads((BASE_RELEASE / "lineage-profile.json").read_bytes())["guest_image_id"])

    def args(self, output, through):
        return Namespace(
            output=output, through=through, archive=ARCHIVE,
            profile=ARCHIVE / "settlement-profile.json",
            active_headers=BASE_RELEASE / "trusted-regtest-headers.json",
            base_image_id=self.base_id, base_receipt=self.seed,
            renewal_image_id=RENEWAL_ID, renewal_host=None, r0vm=None, renewal_image=None,
            checkpoint_verify=Path(CHECKPOINT_VERIFY).resolve(),
        )

    def test_valid_receipt_resumes_with_a_fresh_recipient_after_metadata_is_lost(self):
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            output = Path(directory) / "relay"
            args = self.args(output, "issuance")
            first = run_relay(args)
            step = output / "issuance-0"
            proof = step / "receipt.bin"
            original = proof.stat()
            self.assertFalse(first["steps"][0]["proof_reused"])

            (step / "transaction.bin").unlink()
            (step / "inclusion.json").unlink()
            (step / "report.json").write_text('{"verified":false}', encoding="utf-8")
            (output / "report.json").write_text('{"complete":false}', encoding="utf-8")
            args.base_receipt = output / "unavailable-seed.xz"
            resumed = run_relay(args)

            self.assertTrue(resumed["complete"])
            self.assertTrue(resumed["steps"][0]["proof_reused"])
            self.assertEqual(resumed["steps"][0]["recipient"]["zk_lineage"], "verified")
            self.assertEqual(resumed["steps"][0]["recipient"]["spend_observation"], "unknown")
            self.assertEqual(proof.read_bytes(), self.native_receipt)
            self.assertEqual((proof.stat().st_ino, proof.stat().st_mtime_ns), (original.st_ino, original.st_mtime_ns))
            archived_tx = lzma.decompress((BASE_RELEASE / "issuance-transaction.bin.xz").read_bytes())
            self.assertEqual((step / "transaction.bin").read_bytes(), archived_tx)
            self.assertEqual(json.loads((step / "inclusion.json").read_bytes()),
                             json.loads((BASE_RELEASE / "issuance-inclusion.json").read_bytes()))

    def test_a_real_proof_for_another_output_cannot_resume_or_replace_the_packet(self):
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            output = Path(directory) / "relay"
            issuance, payment = output / "issuance-0", output / "payment-0"
            issuance.mkdir(parents=True)
            payment.mkdir()
            (issuance / "receipt.bin").write_bytes(self.native_receipt)
            (issuance / "report.json").write_text('{"case":"previously verified"}', encoding="utf-8")
            (output / "report.json").write_text('{"complete":true}', encoding="utf-8")
            existing = payment / "receipt.bin"
            existing.write_bytes(self.native_receipt)
            stale_report = payment / "report.json"
            stale_report.write_text('{"recipient":{"zk_lineage":"verified"}}', encoding="utf-8")
            original_files = {path.relative_to(output): path.read_bytes()
                              for path in output.rglob("*") if path.is_file()}

            with self.assertRaisesRegex(ValueError, "payment-0: recipient rejected"):
                run_relay(self.args(output, "payment"))

            self.assertEqual({path.relative_to(output): path.read_bytes()
                              for path in output.rglob("*") if path.is_file()}, original_files)

    def test_occupied_receipt_destination_fails_before_publishing_any_packet(self):
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            output = Path(directory) / "relay"
            occupied = output / "payment-0" / "receipt.bin"
            occupied.mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, "payment-0: receipt destination is occupied"):
                run_relay(self.args(output, "payment"))
            self.assertTrue(occupied.is_dir())
            self.assertEqual(set(output.iterdir()), {occupied.parent})


if __name__ == "__main__":
    unittest.main()
