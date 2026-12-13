"""Check receiver-side binding to an independently selected active block hash."""

from dataclasses import replace
import unittest

from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, hash256

from lineage_inclusion import verify_lineage_inclusion


class LineageInclusionTest(unittest.TestCase):
    def setUp(self):
        self.tx = Transaction((Input(b"a" * 32, 0),), (Output(4_000, b"\x51"), Output(6_000, b"\x51")))
        self.outpoint = Outpoint(self.tx.txid_wire(), 1)
        sibling = b"b" * 32
        header = bytes(36) + hash256(sibling + self.tx.txid_wire()) + bytes(12)
        self.active = {103: hash256(header)[::-1].hex()}
        self.evidence = {"height": 103, "index": 1, "leaf_count": 2, "siblings": [sibling.hex()],
                         "header": header.hex(), "block_hash": self.active[103], "txid": self.tx.txid()}

    def test_accepts_exact_transaction_at_locally_approved_height(self):
        confirmed = verify_lineage_inclusion(self.tx.serialize(), self.outpoint, self.evidence, self.active.get)
        self.assertEqual(confirmed.outputs[self.outpoint.vout].value, 6_000)

    def test_rejects_forged_transaction_and_wrong_output_index(self):
        other_tx = self.tx.with_script(0, b"\x51")
        for raw, outpoint in ((other_tx.serialize(), self.outpoint),
                              (self.tx.serialize(), replace(self.outpoint, vout=2))):
            with self.subTest(outpoint=outpoint), self.assertRaisesRegex(ValueError, "expected outpoint"):
                verify_lineage_inclusion(raw, outpoint, self.evidence, self.active.get)

    def test_rejects_untrusted_height_even_with_valid_header_and_merkle_branch(self):
        evidence = {**self.evidence, "height": 102}
        with self.assertRaisesRegex(ValueError, "trusted active chain"):
            verify_lineage_inclusion(self.tx.serialize(), self.outpoint, evidence, self.active.get)

    def test_rejects_mutated_merkle_path_under_trusted_header(self):
        evidence = {**self.evidence, "siblings": [bytes(32).hex()]}
        with self.assertRaisesRegex(ValueError, "Merkle branch"):
            verify_lineage_inclusion(self.tx.serialize(), self.outpoint, evidence, self.active.get)

    def test_rejects_a_transaction_with_internal_merkle_node_width(self):
        tx = Transaction((Input(b"a" * 32, 0, b"\x01\x01\x75"),), (Output(4_000, b"\x51"),))
        raw = tx.serialize()
        self.assertEqual(len(raw), 64)
        header = bytes(36) + tx.txid_wire() + bytes(12)
        block_hash = hash256(header)[::-1].hex()
        evidence = {"height": 103, "index": 0, "leaf_count": 1, "siblings": [], "header": header.hex(),
                    "block_hash": block_hash, "txid": tx.txid()}
        with self.assertRaisesRegex(ValueError, "ambiguous 64-byte transaction"):
            verify_lineage_inclusion(raw, Outpoint(tx.txid_wire(), 0), evidence, {103: block_hash}.get)


if __name__ == "__main__":
    unittest.main()
