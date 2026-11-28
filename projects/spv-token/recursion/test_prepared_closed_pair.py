"""Focused tests of the emitted statement and the complete output vector."""

from hashlib import sha256
from itertools import product
import unittest

from covenant_backtrace import PROOF_FIELDS
from prepared_closed_pair import CLAIM_BYTES, DOMAIN, META_BYTES, _prefix, settlement_relation
from route_d_batch import token_output
from shared.evaluate import ScriptError, evaluate
from shared.script import decode_num
from shared.transaction import Input, Transaction, hash256, preimage_all
from transfer import COMPACT_SCRIPTCODE


class ClosedSettlementScriptTests(unittest.TestCase):
    def setUp(self):
        self.root = b"R" * 32
        self.policy = b"P" * 32
        self.program = bytes(range(255)) * 390
        self.owner = b"\x02" + b"K" * 32
        self.quantities = (300).to_bytes(8, "little") + (200).to_bytes(8, "little")
        self.states = b"".join(units.to_bytes(8, "little") + self.owner for units in (275, 225))
        self.mint_claim = bytes(CLAIM_BYTES)
        self.transfer_claim = b"\x01" + bytes(i % 251 + 1 for i in range(CLAIM_BYTES - 1))
        self.inputs = tuple(Input(bytes([i]) * 32, 0) for i in range(4))
        self.outputs = tuple(token_output(self.policy, units, self.owner) for units in (275, 225))

    def metadata(self, claim):
        if not claim[0]:
            return bytes(META_BYTES)
        prefix, padding = _prefix(claim, self.program)
        return (b"\x01" + sha256(prefix).digest()
                + (len(prefix) + len(padding)).to_bytes(4, "little") + claim[1:37])

    def evaluate_relation(self, outputs, first, second):
        draft = Transaction(self.inputs, outputs)
        prevouts = b"".join(item.outpoint() for item in self.inputs)
        context = preimage_all(draft, 1, 120_000, COMPACT_SCRIPTCODE)
        stack = ([self.program] + [b"x"] * PROOF_FIELDS
                 + [first + second, self.states, self.quantities, self.policy, prevouts, context])
        return evaluate(settlement_relation(self.root), stack)

    def test_statement_uses_exact_ordered_parent_metadata(self):
        for first, second in product((self.mint_claim, self.transfer_claim), repeat=2):
            with self.subTest(modes=(first[0], second[0])):
                stack, alt = self.evaluate_relation(self.outputs, first, second)
                outpoints = b"".join(item.outpoint() for item in self.inputs[2:])
                wire = (DOMAIN + self.root + self.policy + outpoints + self.quantities
                        + self.metadata(first) + self.metadata(second))
                digest = hash256(wire)
                self.assertEqual(len(alt), 1)
                self.assertEqual(len(stack), PROOF_FIELDS + 2)
                self.assertEqual(tuple(map(decode_num, stack[-2:])),
                                 (int.from_bytes(digest[:16], "big"), int.from_bytes(digest[16:], "big")))

    def test_complete_transaction_hash_rejects_third_copied_output(self):
        with self.assertRaisesRegex(ScriptError, "EQUALVERIFY"):
            self.evaluate_relation(self.outputs + (self.outputs[0],), self.mint_claim, self.mint_claim)
