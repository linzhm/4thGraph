"""Exercise receipt-time preparation with an in-memory queue and inert data."""

from concurrent.futures import Future
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from demo70_token import MANAGED_STATE, SEPARATOR, successor_script
from proof_lineage import POLICY_SCHEMA
from receipt_preparation import ReceiptPreparation, VerifiedPortableReceipt
from shared.pushtx import PUBLIC
from shared.script import asm, push
from shared.transaction import Input, Output, Transaction, blob
from wallet_store import (
    canonical, checkpoint_coin, import_coin, import_recursive_coin, load_coin, prepare_payment, receipt_target, renew_coin,
)


CODE = asm("OP_1")
TOKEN = Output(2000, successor_script(CODE, PUBLIC, 18))
SOURCE = Transaction((Input(bytes(32), 0),), (TOKEN,))
OUTPOINT = f"{SOURCE.txid()}:0"
SUFFIX = push(PUBLIC) + asm("OP_CHECKSIGVERIFY") + push(PUBLIC) + asm("OP_CHECKSIG")
VERIFIER = Transaction((Input(bytes(32), 1),), (Output(1000, CODE + SEPARATOR + SUFFIX),))
POLICY = {
    "schema": POLICY_SCHEMA, "network": "regtest", "anchor": "11" * 32 + ":0",
    "profile_sha256": "22" * 32, "state_encoding": MANAGED_STATE,
    "token_code_sha256": sha256(CODE).hexdigest(),
    "verifier_lock_sha256": sha256(VERIFIER.outputs[0].script).hexdigest(),
}
EXPECT = {"kind": "token", "outpoint": OUTPOINT, "owner": PUBLIC.hex(), "units": 18, "frozen": False}
VERIFIED = {**EXPECT, "network": "regtest", "profile_sha256": POLICY["profile_sha256"],
            "stages": [{"replay_height": 2}]}
PORTABLE = {**VERIFIED, "output_sha256": sha256(TOKEN.serialize()).hexdigest()}
APPROVAL = {"fixture": "approved-local-verifier"}
APPROVAL_ID = sha256(canonical(APPROVAL).encode()).hexdigest()
REQUEST = {"transaction_hex": SOURCE.serialize().hex()}


class InertQueue:
    def __init__(self):
        self.jobs = []

    def submit(self, prepare, target):
        with closing(sqlite3.connect(target.wallet)) as db:
            rows = db.execute("SELECT outpoint FROM token_receipts").fetchall()
            if (target.outpoint,) not in rows:
                assert db.execute("SELECT 1 FROM verified_checkpoints WHERE outpoint = ?",
                                  (target.outpoint,)).fetchone() == (1,)
        future = Future()
        self.jobs.append((future, prepare, target))
        return future

    def run_next(self):
        future, prepare, target = self.jobs[-1]
        if future.set_running_or_notify_cancel():
            try:
                result = prepare(target)
            except Exception as error:
                future.set_exception(error)
            else:
                future.set_result(result)


class ReceiptPreparationTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.wallet = Path(directory.name) / "wallet.sqlite"
        self.queue = InertQueue()
        self.worked = []

        def prepare(target):
            self.worked.append(target)
            return {"fixture_prepared_outpoint": target.outpoint}

        self.preparation = ReceiptPreparation(self.queue, prepare, approval_sha256=APPROVAL_ID)

    def test_received_work_is_enqueued_and_reused_before_warm_payments(self):
        with patch("wallet_store.verify_lineage", return_value=VERIFIED):
            result = import_coin(self.wallet, POLICY, EXPECT, [REQUEST], receipt_preparation=self.preparation)
            self.assertEqual(result["wallet_import"], "added")
            self.assertEqual(len(self.queue.jobs), 1)
            record, verified = load_coin(self.wallet, OUTPOINT)
            target = receipt_target(self.wallet, record, verified)
            future = self.preparation.for_output(target)
            self.assertIs(future, self.queue.jobs[0][0])
            self.assertFalse(future.done())
            self.queue.run_next()
            self.assertEqual(future.result(), {"fixture_prepared_outpoint": OUTPOINT})
            again = import_coin(self.wallet, POLICY, EXPECT, [REQUEST], receipt_preparation=self.preparation)
            self.assertEqual(again["wallet_import"], "already_known")

            witnesses = []
            for units in (7, 8):
                intent = {"recipient": {"owner": PUBLIC.hex(), "units": units}, "verifier": VERIFIER.serialize().hex()}
                result = prepare_payment(self.wallet, OUTPOINT, intent, offline_preview=True)
                self.assertIs(self.preparation.for_output(target), future)
                self.assertEqual(result["wallet"]["outpoint"], OUTPOINT)
                witnesses.append(result["proving"]["public_signals"])

        self.assertNotEqual(*witnesses)
        self.assertEqual(self.worked, [target])
        self.assertEqual(len(self.queue.jobs), 1)

    def test_accepted_portable_receipt_does_not_enqueue_work(self):
        evidence = {"proof": "inert", "inclusion": {"fixture": True}}
        with patch("recursive_receipt.verify_recursive", return_value=PORTABLE):
            verified = import_recursive_coin(self.wallet, POLICY, EXPECT, evidence, APPROVAL, Path("unused"),
                                             receipt_preparation=self.preparation)
        record = {"policy": POLICY, "recursive": evidence}
        target = receipt_target(self.wallet, record, verified)
        self.assertEqual(self.queue.jobs, [])
        self.assertEqual(self.preparation.for_output(target),
                         VerifiedPortableReceipt(APPROVAL_ID, canonical(evidence)))

    def test_later_verified_receipt_supersedes_an_unstarted_job(self):
        with patch("wallet_store.verify_lineage", return_value=VERIFIED):
            import_coin(self.wallet, POLICY, EXPECT, [REQUEST], receipt_preparation=self.preparation)
        pending = self.queue.jobs[0][0]
        evidence = {"proof": "inert"}
        with patch("recursive_receipt.verify_recursive", return_value=PORTABLE):
            verified = import_recursive_coin(self.wallet, POLICY, EXPECT, evidence, APPROVAL, Path("unused"),
                                             receipt_preparation=self.preparation)
        self.assertEqual(verified["wallet_import"], "already_known")
        target = receipt_target(self.wallet, {"policy": POLICY}, verified)
        self.queue.run_next()
        self.assertTrue(pending.cancelled())
        self.assertEqual(self.worked, [])
        self.assertEqual(self.preparation.for_output(target),
                         VerifiedPortableReceipt(APPROVAL_ID, canonical(evidence)))

    def test_existing_portable_is_restored_without_reproving_after_restart(self):
        evidence = {"proof": "inert"}
        with patch("recursive_receipt.verify_recursive", return_value=PORTABLE):
            import_recursive_coin(self.wallet, POLICY, EXPECT, evidence, APPROVAL, Path("unused"))
        with patch("wallet_store.verify_lineage", return_value=VERIFIED):
            result = import_coin(self.wallet, POLICY, EXPECT, [REQUEST], receipt_preparation=self.preparation)
        self.assertEqual(result["wallet_import"], "already_known")
        self.assertEqual(self.queue.jobs, [])
        with patch("recursive_receipt.verify_recursive", return_value=PORTABLE) as verify:
            record, verified = load_coin(self.wallet, OUTPOINT, approval=APPROVAL, verifier=Path("unused"),
                                         receipt_preparation=self.preparation)
        verify.assert_called_once()
        target = receipt_target(self.wallet, record, verified)
        self.assertEqual(self.preparation.for_output(target),
                         VerifiedPortableReceipt(APPROVAL_ID, canonical(evidence)))
        self.assertEqual(self.queue.jobs, [])

    def test_unavailable_executor_preserves_the_accepted_output(self):
        with patch.object(self.queue, "submit", side_effect=RuntimeError("fixture worker closed")):
            with patch("wallet_store.verify_lineage", return_value=VERIFIED):
                result = import_coin(self.wallet, POLICY, EXPECT, [REQUEST], receipt_preparation=self.preparation)
                record, verified = load_coin(self.wallet, OUTPOINT)
        self.assertEqual(result["wallet_import"], "added")
        target = receipt_target(self.wallet, record, verified)
        self.assertIsInstance(self.preparation.for_output(target).exception(), RuntimeError)

    def test_rejected_native_import_does_not_schedule(self):
        with patch("wallet_store.verify_lineage", side_effect=ValueError("fixture refused receipt")):
            with self.assertRaisesRegex(ValueError, "fixture refused receipt"):
                import_coin(self.wallet, POLICY, EXPECT, [REQUEST], receipt_preparation=self.preparation)
        self.assertEqual(self.queue.jobs, [])
        self.assertFalse(self.wallet.exists())

    def test_different_approval_is_not_reused(self):
        evidence = {"proof": "inert"}
        with patch("recursive_receipt.verify_recursive", return_value=PORTABLE):
            verified = import_recursive_coin(self.wallet, POLICY, EXPECT, evidence, {"fixture": "other"}, Path("unused"),
                                             receipt_preparation=self.preparation)
        target = receipt_target(self.wallet, {"policy": POLICY}, verified)
        self.assertIsNone(self.preparation.for_output(target))
        self.assertEqual(self.queue.jobs, [])

    def test_direct_parent_renewal_schedules_the_new_output(self):
        renewed_tx = Transaction((Input(SOURCE.txid_wire(), 0), Input(VERIFIER.txid_wire(), 0)), (TOKEN,))
        new_outpoint = f"{renewed_tx.txid()}:0"
        next_expected = {**EXPECT, "outpoint": new_outpoint}
        renewed = {**VERIFIED, "outpoint": new_outpoint, "stages": [{"replay_height": 3}]}
        with patch("wallet_store.verify_lineage", return_value=VERIFIED):
            import_coin(self.wallet, POLICY, EXPECT, [REQUEST])
            checkpoint_coin(self.wallet, OUTPOINT)
        with patch("wallet_store.verify_lineage", return_value=renewed):
            result = renew_coin(self.wallet, POLICY, next_expected, {"transaction_hex": renewed_tx.serialize().hex()},
                                receipt_preparation=self.preparation)
        self.assertEqual(result["wallet_checkpoint"], "added")
        self.assertEqual([job[2].outpoint for job in self.queue.jobs], [new_outpoint])
