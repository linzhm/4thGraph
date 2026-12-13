"""Check the lineage guest relation against archived ColorRoot transactions."""

from dataclasses import replace
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path
from shutil import which
import subprocess
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.benchmark.validation import chain_verdict
from fourthgraph.bsv.script import push
from projects.coloroot.protocol.spend import UTXO, build_spend, signing_request
from fourthgraph.bsv.transaction import Outpoint, Transaction
from fourthgraph.replay.workflow import TestKeys

from contract import SIGHASH, SettlementPolicy
from lineage import encode_witness, load_policy, receipt_claim, select_witness_transactions, verify_confirmed_receipt
from lineage_risc0 import Risc0Verifier
from settlement_receipt import parse_outpoint


DEMO = Path(__file__).resolve().parent
ARCHIVE = DEMO.parents[1] / "versions" / "v0.1.1"
NATIVE = "colorroot-lineage-native"
CARGO = which("cargo")
CHECKPOINT_VERIFY = os.environ.get("CR_CHECKPOINT_VERIFY")


@unittest.skipUnless(CHECKPOINT_VERIFY, "requires the pinned SPV Token checkpoint-verify binary")
class ColdProofTest(unittest.TestCase):
    def test_confirmed_issuance_receipt_and_outpoint_substitution(self):
        release = ARCHIVE.parent / "v0.1.2"
        policy = load_policy(ARCHIVE / "settlement-profile.json")
        evidence = json.loads((release / "lineage-evidence.json").read_bytes())
        recipient = evidence["issuance"]["recipient"]
        headers = json.loads((release / "trusted-regtest-headers.json").read_bytes())
        verifier = Risc0Verifier(Path(CHECKPOINT_VERIFY).resolve())
        with TemporaryDirectory(prefix="colorroot-cold-proof-") as scratch:
            proof = Path(scratch) / "proof.bin"
            proof.write_bytes(lzma.decompress((release / "issuance-receipt.bin.xz").read_bytes()))
            request = {
                "raw_tx": lzma.decompress((release / "issuance-transaction.bin.xz").read_bytes()),
                "expected": parse_outpoint(recipient["outpoint"]), "expected_sats": recipient["colored_sats"],
                "expected_owner": bytes.fromhex(recipient["owner_key"]), "policy": policy,
                "evidence": json.loads((release / "issuance-inclusion.json").read_bytes()),
                "active_header": lambda height: headers.get(str(height)), "proof": proof,
                "approved_image_id": bytes.fromhex(recipient["image_id"]), "verifier": verifier,
            }
            report = verify_confirmed_receipt(**request)
            self.assertEqual((report["zk_lineage"], report["inclusion"], report["spend_observation"]),
                             ("verified", "verified", "unknown"))
            self.assertEqual((report["confirmations"], report["confirmation_basis"]),
                             (1, "verified_inclusion_lower_bound"))
            tip_height = max(map(int, headers))
            at_tip = verify_confirmed_receipt(**request, trusted_tip_height=tip_height)
            self.assertEqual(at_tip["confirmations"], tip_height - report["height"] + 1)
            self.assertEqual(at_tip["confirmation_basis"], "local_active_tip")
            self.assertEqual(at_tip["trusted_tip"], {"height": tip_height, "block_hash": headers[str(tip_height)]})
            self.assertEqual(at_tip["spend_observation"], "unknown")
            self.assertEqual(at_tip["journal"], report["journal"])
            with self.assertRaisesRegex(ValueError, "trusted tip height is not in the locally trusted active chain"):
                verify_confirmed_receipt(**request, trusted_tip_height=tip_height + 1)
            with self.assertRaisesRegex(ValueError, "trusted tip height must be at or after the inclusion height"):
                verify_confirmed_receipt(**request, trusted_tip_height=report["height"] - 1)
            changed_image = {**request, "approved_image_id": bytes(32)}
            with self.assertRaises(RuntimeError):
                verify_confirmed_receipt(**changed_image)

            # The old proof must fail even if a different transaction spends from
            # this issuance on the same adopted chain and has the same amount.
            settlement = json.loads((ARCHIVE / "regtest.json").read_bytes())
            payment = settlement["cases"]["payment"]
            with lzma.open(ARCHIVE / "transactions.json.xz", "rt", encoding="utf-8") as data:
                raw_payment = bytes.fromhex(json.load(data)[payment["txid"]])
            changed_output = {
                **request, "raw_tx": raw_payment, "evidence": payment["inclusion"],
                "expected": parse_outpoint(settlement["settlement_receipts"]["payment-0"]["outpoint"]),
                "expected_owner": bytes.fromhex(settlement["settlement_receipts"]["payment-0"]["owner_key"]),
            }
            with self.assertRaisesRegex(RuntimeError, "different checkpoint digest"):
                verify_confirmed_receipt(**changed_output)


@unittest.skipUnless(CARGO, "requires cargo to build the native lineage guest")
class LineageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        guest = DEMO / "lineage_guest"
        target_dir = guest / "target"
        subprocess.run([CARGO, "build", "--locked", "--quiet", "--manifest-path", str(guest / "Cargo.toml"),
                        "--target-dir", str(target_dir), "--bin", NATIVE], check=True)
        cls.native = target_dir / "debug" / NATIVE
        profile = json.loads((ARCHIVE / "settlement-profile.json").read_bytes())
        report = json.loads((ARCHIVE / "regtest.json").read_bytes())
        cls.policy = SettlementPolicy(parse_outpoint(profile["issuance_anchor"]),
                                      bytes.fromhex(profile["policy_sha256"]),
                                      bytes.fromhex(profile["companion_script_field_sha256"]))
        with lzma.open(ARCHIVE / "transactions.json.xz", "rt", encoding="utf-8") as archive:
            cls.transactions = {txid: Transaction.parse(bytes.fromhex(raw)) for txid, raw in json.load(archive).items()}
        cls.cases = {name: cls.transactions[entry["txid"]] for name, entry in report["cases"].items()}

    def invoke(self, target, transactions, *, policy=None):
        witness = encode_witness(policy=policy or self.policy, target=target, transactions=transactions)
        with TemporaryDirectory(prefix="colorroot-lineage-test-") as scratch:
            request = Path(scratch) / "witness.bin"
            journal = Path(scratch) / "journal.bin"
            request.write_bytes(witness)
            result = subprocess.run([str(self.native), str(request), str(journal)],
                                    capture_output=True, text=True, timeout=90)
            return result, journal.read_bytes() if journal.exists() else None

    def assert_lineage_rejected(self, target, transactions, reason):
        verdict, journal = self.invoke(target, transactions)
        self.assertNotEqual(verdict.returncode, 0)
        self.assertIn(reason, verdict.stderr)
        self.assertIsNone(journal)

    def test_archived_issuance_both_transferred_parents_and_merge(self):
        left, right, merge = (self.cases[name] for name in ("left", "right", "merge"))
        self.assertNotEqual(left.txid(), right.txid())
        self.assertEqual([(vin.txid, vin.vout) for vin in merge.inputs[:2]],
                         [(left.txid_wire(), 0), (right.txid_wire(), 0)])
        for name, tx, expected_sats in (("issuance", self.cases["issuance"], 10_000),
                                       ("left", left, 4_000), ("right", right, 6_000), ("merge", merge, 10_000)):
            with self.subTest(case=name):
                target = Outpoint(tx.txid_wire(), 0)
                output = tx.outputs[0]
                self.assertEqual(output.value, expected_sats)
                verdict, journal = self.invoke(target, self.transactions.values())
                self.assertEqual(verdict.returncode, 0, verdict.stderr)
                self.assertEqual(journal, receipt_claim(self.policy, target, output))

    def test_missing_parent_on_either_merge_branch_rejects(self):
        target = Outpoint(self.cases["merge"].txid_wire(), 0)
        for parent_name in ("left", "right"):
            with self.subTest(parent=parent_name):
                missing = self.cases[parent_name].txid()
                remaining = [tx for txid, tx in self.transactions.items() if txid != missing]
                self.assert_lineage_rejected(target, remaining, "missing ancestor transaction")

    def test_batch_lineage_uses_the_actual_slot_without_opening_the_batch_parent(self):
        archive = ARCHIVE.parent / "v0.1.3"
        policy = load_policy(archive / "settlement-profile.json")
        cases = json.loads((archive / "regtest.json").read_bytes())["cases"]
        with lzma.open(archive / "transactions.json.xz", "rt", encoding="utf-8") as raw:
            transactions = {bytes.fromhex(txid)[::-1]: Transaction.parse(bytes.fromhex(wire))
                            for txid, wire in json.load(raw).items()}
        batch = transactions.pop(policy.verifier_funding_txid)
        merged = transactions[bytes.fromhex(cases["merge"]["txid"])[::-1]]
        target = Outpoint(merged.txid_wire(), 0)
        selected = select_witness_transactions(policy, target, transactions)
        self.assertNotIn(batch, selected)
        passed, journal = self.invoke(target, selected, policy=policy)
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertEqual(journal, receipt_claim(policy, target, merged.outputs[0]))

        respend = transactions[bytes.fromhex(cases["respend"]["txid"])[::-1]]
        for changes, failure in (({"vout": 6}, "incorrect proof companion batch slot"),
                                 ({"txid": bytes(32)}, "incorrect proof companion batch slot"),
                                 ({"vout": 0}, "a verifier batch slot was consumed twice")):
            with self.subTest(changes=changes):
                changed = replace(respend, inputs=(*respend.inputs[:-1], replace(respend.inputs[-1], **changes)))
                target = Outpoint(changed.txid_wire(), 0)
                verdict, journal = self.invoke(target, (*selected, changed), policy=policy)
                self.assertNotEqual(verdict.returncode, 0)
                self.assertIn(failure, verdict.stderr)
                self.assertIsNone(journal)

    def test_wrong_parent_output_index_rejects(self):
        merge = self.cases["merge"]
        # The right parent has token vout 0 and ordinary sponsor change at vout 1.
        # A second case selects a nonexistent vout in the same actual parent.
        right = self.cases["right"]
        self.assertEqual(merge.inputs[1].txid, right.txid_wire())
        for bad_vout, reason in ((1, "output is not a canonical ColorRoot coin"),
                                  (len(right.outputs), "ancestor output index out of range")):
            with self.subTest(vout=bad_vout):
                changed = replace(merge, inputs=(merge.inputs[0], replace(merge.inputs[1], vout=bad_vout),
                                                 *merge.inputs[2:]))
                self.assert_lineage_rejected(Outpoint(changed.txid_wire(), 0),
                                             (*self.transactions.values(), changed), reason)

    def test_valid_ordinary_payment_cannot_issue_a_copied_token(self):
        # Fund a second output matching the approved anchor's script and
        # amount. Authorize both counterfeit issuance inputs with the same
        # fixture key and copy the actual issuance outputs byte for byte.
        keys = TestKeys()
        approved_anchor = UTXO(self.cases["fund-issuer-anchor"], self.policy.anchor.vout)
        source = UTXO(self.cases["fund-payment"], 0)
        sponsor = UTXO(self.cases["fund-issuance"], 0)

        def sign_ordinary(draft, previous):
            signed = draft
            for vin, funding in enumerate(previous):
                request = signing_request("colorroot-counterfeit-fixture", draft, vin, funding, "operator",
                                          keys.public["operator"], SIGHASH, funding.output.script)
                witness = push(keys.sign(request) + bytes([SIGHASH])) + push(request.public_key)
                signed = signed.with_script(vin, witness)
            self.assertTrue(chain_verdict(signed, tuple(funding.parent for funding in previous)),
                            "fixture must pass ordinary Bitcoin Script")
            return signed

        anchor_change = replace(source.output, value=source.output.value - approved_anchor.output.value - 1_000)
        draft = build_spend((source,), (approved_anchor.output, anchor_change))
        replacement_anchor = UTXO(sign_ordinary(draft, (source,)), 0)
        issuance = self.cases["issuance"]
        draft = build_spend((replacement_anchor, sponsor), issuance.outputs)
        forged = sign_ordinary(draft, (replacement_anchor, sponsor))
        self.assertEqual(approved_anchor.outpoint, self.policy.anchor)
        self.assertNotEqual(replacement_anchor.outpoint, self.policy.anchor)
        self.assertEqual(replacement_anchor.output, approved_anchor.output)
        self.assertEqual(forged.outputs, issuance.outputs)
        self.assert_lineage_rejected(Outpoint(forged.txid_wire(), 0),
                                     (*self.transactions.values(), replacement_anchor.parent, forged),
                                     "no authorized issuance anchor")

    def test_distinct_merge_branches_cannot_consume_one_ancestor_twice(self):
        from ecdsa.util import sigencode_der_canonize

        keys = TestKeys()
        split = self.cases["split"]
        sponsor = UTXO(self.cases["fund-split"], 0)
        request = signing_request("colorroot-branch-conflict", split, 1, sponsor, "operator",
                                  keys.public["operator"], SIGHASH, sponsor.output.script)
        signature = keys.keys["operator"].sign_digest_deterministic(
            request.digest, hashfunc=sha256, sigencode=sigencode_der_canonize, extra_entropy=b"alternate sponsor")
        alternate = split.with_script(1, push(signature + bytes([SIGHASH])) + push(request.public_key))
        self.assertNotEqual(split.txid_wire(), alternate.txid_wire())
        self.assertTrue(chain_verdict(alternate, (self.cases["respend"], sponsor.parent,
                                                  self.cases["prepare-split"])))
        # The two splits have valid Scripts independently and spend the same
        # colored input. The descendants below only exercise the guest's
        # graph check, which treats adopted-chain validation separately.
        right = self.cases["right"]
        forked_right = replace(right, inputs=(replace(right.inputs[0], txid=alternate.txid_wire()),
                                              *right.inputs[1:]))
        merge = self.cases["merge"]
        forked_merge = replace(merge, inputs=(merge.inputs[0], replace(merge.inputs[1], txid=forked_right.txid_wire()),
                                              *merge.inputs[2:]))
        self.assert_lineage_rejected(Outpoint(forked_merge.txid_wire(), 0),
                                     (*self.transactions.values(), alternate, forked_right, forked_merge),
                                     "a colored outpoint was consumed twice")


if __name__ == "__main__":
    unittest.main()
