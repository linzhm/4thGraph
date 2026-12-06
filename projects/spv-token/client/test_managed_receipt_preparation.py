"""Check the local prover input handoff with unsigned transactions and inert receipts."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from demo70_token import successor_script
from managed_receipt_preparation import managed_receipt_preparation
from receipt_preparation import VerifiedPortableReceipt
from recursive_receipt import APPROVAL_SCHEMA, digest
from shared.script import push
from shared.transaction import Input, Output, Transaction, hash256, preimage_all
from test_receipt_preparation import CODE, EXPECT, InertQueue, POLICY, SOURCE, VERIFIER
from wallet_store import import_coin, import_recursive_coin, receipt_target


PROFILE = {"approval": "test-only", "asset_id": "ab" * 32}
DEPLOYMENT = {**POLICY, "profile": PROFILE, "profile_sha256": digest(PROFILE)}
PROFILE_HASH = bytes.fromhex(DEPLOYMENT["profile_sha256"])
SCRIPT_CODE = VERIFIER.outputs[0].script
GUEST_POLICY = {
    "profile_sha256": list(PROFILE_HASH),
    "anchor": {"txid_wire": [17] * 32, "vout": 0},
    "right_output_sha256": [2] * 32,
    "mint_output_sha256": [3] * 32,
    "token_code_sha256": list(bytes.fromhex(DEPLOYMENT["token_code_sha256"])),
    "verifier_lock_sha256": list(bytes.fromhex(DEPLOYMENT["verifier_lock_sha256"])),
    "verifier_satoshis": VERIFIER.outputs[0].value,
    "verifier_script_code": list(SCRIPT_CODE),
}
LINEAGE_POLICY = sha256(
    b"4thGraph/demo70/lineage-policy/v1\0" + PROFILE_HASH + bytes([17]) * 32 + bytes(4)
    + bytes([2]) * 32 + bytes([3]) * 32 + bytes.fromhex(DEPLOYMENT["token_code_sha256"])
    + bytes.fromhex(DEPLOYMENT["verifier_lock_sha256"]) + VERIFIER.outputs[0].value.to_bytes(8, "little")
    + sha256(SCRIPT_CODE).digest()
).hexdigest()
APPROVAL = {"schema": APPROVAL_SCHEMA, "deployment_sha256": digest(DEPLOYMENT),
            "lineage_policy_sha256": LINEAGE_POLICY, "image_id": "de" * 32, "verifier_sha256": "ad" * 32}
INERT_PROOF = b"predecessor fixture"
HOLDER = bytes.fromhex(EXPECT["owner"])
ORDINARY_ACTION = HOLDER + bytes([6])
PAYMENT = Output(700, successor_script(CODE, HOLDER, 6))
CHANGE = Output(1200, successor_script(CODE, HOLDER, 12))


def received(action=ORDINARY_ACTION):
    # The first push is inert. No PK, signature or Script verifier is used here.
    witness = push(b"inert") + push(PROFILE_HASH) + push(action)
    return Transaction((Input(SOURCE.txid_wire(), 0, witness), Input(VERIFIER.txid_wire(), 0)), (PAYMENT, CHANGE))


def expect_change(tx):
    return {**EXPECT, "outpoint": f"{tx.txid()}:1", "units": 12}


class ManagedReceiptPreparationTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.wallet = Path(directory.name) / "wallet.sqlite"
        self.queue = InertQueue()
        self.parent = Mock(return_value=(INERT_PROOF, 2))
        self.preparation = managed_receipt_preparation(self.queue, approval=APPROVAL, guest_policy=GUEST_POLICY,
                                                       predecessor=self.parent)
        subprocess_call = patch("subprocess.run", side_effect=AssertionError("no subprocess in readiness tests"))
        subprocess_call.start()
        self.addCleanup(subprocess_call.stop)

    def accept(self, transaction):
        self.expect = expect_change(transaction)
        self.verified = {**self.expect, "profile_sha256": DEPLOYMENT["profile_sha256"]}
        self.record = {"policy": DEPLOYMENT, "requests": [{"transaction_hex": transaction.serialize().hex()}]}
        with patch("wallet_store.verify_lineage", return_value=self.verified):
            return import_coin(self.wallet, DEPLOYMENT, self.expect, self.record["requests"],
                               receipt_preparation=self.preparation)

    def test_acceptance_prepares_existing_local_command_once(self):
        tx = received()
        self.assertEqual(self.accept(tx)["wallet_import"], "added")
        self.assertEqual(len(self.queue.jobs), 1)
        target = receipt_target(self.wallet, self.record, self.verified)
        future = self.preparation.for_output(target)
        self.assertFalse(future.done())
        self.queue.run_next()
        self.parent.assert_called_once_with(f"{SOURCE.txid()}:0")

        prover, guest = Path("local/payment-binding"), Path("local/lineage-guest")
        argv = future.result().stage(self.wallet.parent / "ready", prover=prover, guest=guest)
        self.assertEqual(argv[:3], (prover.resolve(), "renew-lineage", guest.resolve()))
        policy, raw, assumption, expected, output = argv[3:]
        self.assertEqual(json.loads(policy.read_bytes()), GUEST_POLICY)
        self.assertEqual(raw.read_bytes(), tx.serialize())
        self.assertEqual(assumption.read_bytes(), INERT_PROOF)
        statement = json.loads(expected.read_bytes())
        self.assertEqual(bytes(statement["policy_sha256"]).hex(), LINEAGE_POLICY)
        self.assertEqual(statement["coin"]["outpoint"], {"txid_wire": list(tx.txid_wire()), "vout": 1})
        self.assertEqual(bytes(statement["coin"]["output_sha256"]), sha256(CHANGE.serialize()).digest())
        self.assertEqual(statement["token_input"], {"txid_wire": list(SOURCE.txid_wire()), "vout": 0})
        self.assertEqual(statement["transfer_count"], 3)
        self.assertEqual(bytes(statement["verifier_forkid_all"]),
                         hash256(preimage_all(tx, 1, VERIFIER.outputs[0].value, SCRIPT_CODE)))
        self.assertFalse(output.exists())

        self.assertEqual(self.accept(tx)["wallet_import"], "already_known")
        self.assertIs(self.preparation.for_output(target), future)
        self.assertEqual(len(self.queue.jobs), 1)
        self.parent.assert_called_once()

    def test_verified_portable_reuses_receipt_without_predecessor_lookup(self):
        tx = received()
        expect = expect_change(tx)
        verified = {**expect, "output_sha256": sha256(CHANGE.serialize()).hexdigest()}
        evidence = {"proof": "fixture"}
        with patch("recursive_receipt.verify_recursive", return_value=verified):
            import_recursive_coin(self.wallet, DEPLOYMENT, expect, evidence, APPROVAL, Path("unused"),
                                  receipt_preparation=self.preparation)
        target = receipt_target(self.wallet, {"policy": DEPLOYMENT}, verified)
        self.assertIsInstance(self.preparation.for_output(target), VerifiedPortableReceipt)
        self.assertEqual(self.queue.jobs, [])
        self.parent.assert_not_called()

    def test_missing_predecessor_blocks_command_preparation(self):
        self.parent.return_value = None
        self.assertEqual(self.accept(received())["wallet_import"], "added")
        future, _, target = self.queue.jobs[0]
        self.queue.run_next()
        self.assertIs(self.preparation.for_output(target), future)
        with self.assertRaisesRegex(ValueError, "missing managed predecessor receipt"):
            future.result()
        self.parent.assert_called_once_with(f"{SOURCE.txid()}:0")

    def test_management_action_stays_out_of_this_adapter(self):
        self.accept(received(b"FZ"))
        future, _, _ = self.queue.jobs[0]
        self.queue.run_next()
        with self.assertRaisesRegex(ValueError, "supports ordinary transfer only"):
            future.result()
        self.parent.assert_not_called()

    def test_guest_policy_must_match_local_approval(self):
        with self.assertRaisesRegex(ValueError, "guest policy differs from the local approval"):
            managed_receipt_preparation(self.queue, approval=APPROVAL,
                                        guest_policy={**GUEST_POLICY, "verifier_satoshis": 42}, predecessor=self.parent)
        self.assertEqual(self.queue.jobs, [])
