"""Inert receipt controls for the local wallet adapter."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction
from fourthgraph.verification import detached_receipt

from lifecycle import Coin, owner_lock
from wallet_fixture import Wallet


class TestWalletFixture(unittest.TestCase):
    def test_equal_sibling_and_absent_receipt(self):
        previous = Transaction((Input(bytes(32), 0xFFFFFFFF),), (Output(2_000, owner_lock("r1")),))
        source = Outpoint(previous.txid_wire(), 0)
        same_output = Output(500, owner_lock("r2"))
        payment = Transaction((Input(source.txid, source.vout),), (same_output, same_output))
        recipient = Coin("r2", "token", 39, "r2", payment, 0, 1)
        sibling = replace(recipient, vout=1)
        self.assertEqual((recipient.units, recipient.output), (sibling.units, sibling.output))
        packet = detached_receipt.Receipt("fixture", ((0, source),), recipient.outpoint,
                                          b"inert placeholder", b"inert opening")
        with TemporaryDirectory() as tmp:
            wallet = Wallet(Path(tmp), "r2", "fixture", detached_receipt)
            self.assertEqual(wallet.inspect(payment, recipient, packet).proof_status, "unavailable")
            wrong = wallet.inspect(payment, recipient, replace(packet, output=sibling.outpoint))
            self.assertEqual((wrong.proof_status, wrong.reason), ("rejected", "output_mismatch"))
            missing = wallet.inspect(payment, recipient, None)
            self.assertEqual((missing.proof_status, missing.reason), ("rejected", "missing_receipt"))
            self.assertTrue(wallet.save(payment, recipient, packet, (previous,))[0])
            self.assertFalse(wallet.save(payment, recipient, packet, (previous,))[0])
            reopened = Wallet(Path(tmp), "r2", "fixture", detached_receipt)
            restored, report = reopened.restore(recipient.outpoint, recipient.role, recipient.units, recipient.height)
            self.assertEqual(restored, recipient)
            self.assertEqual(report.proof_status, "unavailable")
            self.assertEqual(len(list(Path(tmp).iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
