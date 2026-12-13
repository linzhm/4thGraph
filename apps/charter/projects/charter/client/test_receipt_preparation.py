"""Receipt scheduling tests with a real local wallet and inert verification."""

from concurrent.futures import Future
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from demo70_token import MANAGED_STATE
from receipt_preparation import ReceiptPreparation, VerifiedPortableReceipt
from shared.transaction import Input, Output, Transaction
from wallet_store import (
    canonical, import_coin, import_recursive_coin, load_coin, receipt_target, save_checkpoint,
)


OUTPUT = Output(1, b"\x51")
SOURCE = Transaction((Input(b"\x11" * 32, 0),), (OUTPUT,))
OUTPOINT = f"{SOURCE.txid()}:0"
POLICY = {"network": "regtest", "state_encoding": MANAGED_STATE}
EXPECT = {"kind": "token", "outpoint": OUTPOINT}
VERIFIED = {**EXPECT, "stages": [{"replay_height": 2}]}
PORTABLE = {**VERIFIED, "output_sha256": sha256(OUTPUT.serialize()).hexdigest()}
APPROVAL = {"fixture": "approved-local-verifier"}
APPROVAL_ID = sha256(canonical(APPROVAL).encode()).hexdigest()
DEPLOYMENT = sha256(canonical(POLICY).encode()).hexdigest()
REQUEST = {"transaction_hex": SOURCE.serialize().hex()}


class InertQueue:
    def __init__(self, table="token_receipts"):
        self.table = table
        self.jobs = []

    def submit(self, prepare, target):
        with closing(sqlite3.connect(target.wallet)) as db:
            statement = f"SELECT outpoint FROM {self.table} WHERE outpoint = ?"
            assert db.execute(statement, (target.outpoint,)).fetchone() == (target.outpoint,)
        future = Future()
        self.jobs.append((future, prepare, target))
        return future

    def finish(self):
        future, prepare, target = self.jobs[-1]
        future.set_result(prepare(target))


class ReceiptPreparationTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.wallet = Path(directory.name) / "wallet.sqlite"
        self.queue = InertQueue()
        self.worked = []
        self.preparation = self.scheduler(self.queue)

    def scheduler(self, queue, *, deployment=DEPLOYMENT):
        return ReceiptPreparation(queue, self.prepare, approval_sha256=APPROVAL_ID, deployment_sha256=deployment)

    def prepare(self, target):
        self.worked.append(target)
        return target.outpoint

    def import_native(self, **kwargs):
        with patch("wallet_store.verify_lineage", return_value=VERIFIED):
            return import_coin(self.wallet, POLICY, EXPECT, [REQUEST], **kwargs)

    def load_native(self):
        with patch("wallet_store.verify_lineage", return_value=VERIFIED):
            return load_coin(self.wallet, OUTPOINT)

    def import_portable(self, approval=APPROVAL):
        with patch("recursive_receipt.verify_recursive", return_value=PORTABLE):
            return import_recursive_coin(self.wallet, POLICY, EXPECT, {"proof": "inert"}, approval,
                                         Path("unused"), receipt_preparation=self.preparation)

    def test_native_receive_submits_one_exact_output_after_commit(self):
        self.assertEqual(self.import_native(receipt_preparation=self.preparation)["wallet_import"], "added")
        self.assertEqual(len(self.queue.jobs), 1)
        record, verified = self.load_native()
        target = receipt_target(self.wallet, record, verified)
        self.assertEqual(target.output_sha256, PORTABLE["output_sha256"])
        self.assertEqual(target.deployment_sha256, DEPLOYMENT)
        job = self.preparation.for_output(target)
        self.assertIs(job, self.queue.jobs[0][0])
        self.assertFalse(job.done())
        self.queue.finish()
        self.assertEqual(job.result(), OUTPOINT)
        self.assertEqual(self.import_native(receipt_preparation=self.preparation)["wallet_import"], "already_known")
        self.assertIs(self.preparation.for_output(target), job)
        self.assertEqual(self.worked, [target])
        self.assertEqual(len(self.queue.jobs), 1)

    def test_existing_portable_receipt_is_restored_without_queue_work(self):
        self.import_portable()
        restarted = self.scheduler(self.queue)
        with patch("recursive_receipt.verify_recursive", return_value=PORTABLE) as verify:
            record, verified = load_coin(self.wallet, OUTPOINT, approval=APPROVAL, verifier=Path("unused"),
                                         receipt_preparation=restarted)
        verify.assert_called_once()
        target = receipt_target(self.wallet, record, verified)
        self.assertEqual(restarted.for_output(target), VerifiedPortableReceipt(APPROVAL_ID, '{"proof":"inert"}'))
        self.assertEqual(self.queue.jobs, [])

    def test_wrong_approval_never_exposes_portable_receipt(self):
        self.import_portable({"fixture": "other-verifier"})
        target = receipt_target(self.wallet, {"policy": POLICY}, PORTABLE)
        self.assertIsNone(self.preparation.for_output(target))
        self.assertEqual(self.queue.jobs, [])

    def test_wrong_deployment_does_not_submit(self):
        self.import_native(receipt_preparation=self.scheduler(self.queue, deployment="11" * 32))
        self.assertEqual(self.queue.jobs, [])

    def test_verified_checkpoint_uses_same_commit_boundary(self):
        queue = InertQueue("verified_checkpoints")
        result = save_checkpoint(self.wallet, POLICY, REQUEST["transaction_hex"], VERIFIED, "fixture",
                                 receipt_preparation=self.scheduler(queue))
        self.assertEqual(result["wallet_checkpoint"], "added")
        self.assertEqual(queue.jobs[0][2].output_sha256, PORTABLE["output_sha256"])

    def test_failed_wallet_verification_never_submits(self):
        with (patch("wallet_store.verify_lineage", side_effect=ValueError("not accepted")),
              self.assertRaisesRegex(ValueError, "not accepted")):
            import_coin(self.wallet, POLICY, EXPECT, [REQUEST], receipt_preparation=self.preparation)
        self.assertEqual(self.queue.jobs, [])
        self.assertFalse(self.wallet.exists())

    def test_closed_executor_cannot_undo_committed_wallet_admission(self):
        class Closed:
            def submit(self, prepare, target):
                raise RuntimeError("executor closed")

        preparation = self.scheduler(Closed())
        self.assertEqual(self.import_native(receipt_preparation=preparation)["wallet_import"], "added")
        record, verified = self.load_native()
        target = receipt_target(self.wallet, record, verified)
        with self.assertRaisesRegex(RuntimeError, "executor closed"):
            preparation.for_output(target).result()
