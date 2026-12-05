"""Check inclusion proofs and exercise the live regtest funding boundary."""

from dataclasses import replace
import os
from pathlib import Path
import unittest

from fourthgraph.benchmark.cases import native_coin, payment
from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, hash256

from regtest import RegtestDemo, _inclusion_path, verify_inclusion


class InclusionTest(unittest.TestCase):
    def test_odd_merkle_path_and_its_commitments(self):
        txs = [Transaction((Input(bytes([i]) * 32, 0),), (Output(i, b"\x51"),)) for i in range(1, 4)]
        a, b, c = (item.txid_wire() for item in txs)
        root = hash256(hash256(a + b) + hash256(c + c))
        header = bytes(36) + root + bytes(12)
        evidence = {"header": header.hex(), "block_hash": hash256(header)[::-1].hex(), "txid": txs[-1].txid(),
                    **_inclusion_path(txs[-1], [tx.txid() for tx in txs])}
        verify_inclusion(txs[-1], evidence)
        for change, message in (({"siblings": [a.hex(), evidence["siblings"][1]]}, "Merkle branch"),
                                ({"txid": txs[0].txid()}, "different transaction"),
                                ({"block_hash": bytes(32).hex()}, "block header")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, message):
                verify_inclusion(txs[-1], {**evidence, **change})


@unittest.skipUnless(os.environ.get("REGTEST_URL"), "run with tools/verify_node.sh")
class LiveRegtestTest(unittest.TestCase):
    def test_funding_direct_parent_and_live_chain_observations(self):
        node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
        demo = RegtestDemo(node)
        source = native_coin("colorroot-regtest-source", 50_000)
        recipient = native_coin("colorroot-regtest-recipient", 49_000)
        parent, funded = demo.fund((source.output,))
        verify_inclusion(parent, funded["inclusion"])
        source_outpoint = Outpoint(parent.txid_wire(), 0)
        self.assertEqual(demo.observe(source_outpoint)["status"], "unspent")

        spend = payment(((parent, 0, source, 0x41),), (recipient,), Path.cwd(), fee=1_000).tx
        self.assertEqual(demo.parents(spend)[0].parent, parent)
        mined = demo.mine(spend)
        verify_inclusion(spend, mined["inclusion"])
        spent = demo.observe(source_outpoint)
        received = demo.observe(Outpoint(spend.txid_wire(), 0))
        self.assertEqual(spent["status"], "spent")
        self.assertEqual(spent["spending_txid"], spend.txid())
        self.assertEqual(spent["tip"], received["tip"])
        self.assertEqual(received["status"], "unspent")
        self.assertEqual(demo.observe(Outpoint(spend.txid_wire(), 1))["status"], "unknown")

        # The wallet selects positive-value funding. The demo can explicitly
        # sign preparation into a lone zero-value custom output.
        prep_source = native_coin("colorroot-regtest-preparation", 1_000)
        prep_parent, _ = demo.fund((prep_source.output,))
        zero = replace(recipient, output=Output(0, b"\x51"))
        prep = payment(((prep_parent, 0, prep_source, 0x41),), (zero,), Path.cwd(), fee=1_000).tx
        verify_inclusion(prep, demo.mine(prep)["inclusion"])
        self.assertEqual(demo.observe(Outpoint(prep.txid_wire(), 0))["status"], "unspent")


if __name__ == "__main__":
    unittest.main()
