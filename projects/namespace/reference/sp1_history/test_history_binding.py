"""Check the reusable SP1 binding words against the exact native renewal input."""

from hashlib import sha256
from pathlib import Path
from struct import pack
import unittest

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm
from fourthgraph.compiler.script.builder import ScriptBuilder

from namespace_project.direct_fixed_bid import SIGHASH, tx
from namespace_project.direct_fixed_source import RESERVE

from sp1_history.native import signed_history


SOURCE = Path(__file__).resolve().parents[2] / "forth/sp1-history-claim.fth"


class HistoryBindingTest(unittest.TestCase):
    def test_renewal_uses_actual_lease_and_binds_recursion_fields(self):
        _, (_, transfer, renew), claims = signed_history()
        lease = transfer.outputs[0]
        expected = claims[-2]
        context = expected[:32]
        state, code = lease.script[2:131], lease.script[132:]
        preimage = tx.preimage_forkid(renew, 0, RESERVE, code, SIGHASH)

        # Unit-test field bytes only. The complete recursive proof is not provided here.
        vk, root = pack("<8I", *range(1, 9)), pack("<8I", *range(11, 19))
        public = bytearray(924)
        public[:128] = pack("<32I", *sha256(expected).digest())
        public[760:792] = vk
        public[792:824] = root
        public[880:884] = pack("<I", 1)
        builder = ScriptBuilder.from_file(SOURCE, bindings={
            "sp1-namespace-program-vk": vk, "sp1-namespace-recursion-root": root,
            "sp1-namespace-lease-amount": pack("<Q", RESERVE),
        })
        claim = builder.emit("sp1-namespace-native-statement", b"")
        bind = builder.emit("sp1-namespace-bind-history", b"")

        self.assertEqual(evaluate(claim, [context, preimage, state]), ([expected], []))
        self.assertEqual(evaluate(bind, [expected, bytes(public)]), ([expected], []))
        combined = claim + asm("OP_SWAP") + bind
        self.assertEqual(evaluate(combined, [bytes(public), context, preimage, state]), ([expected], []))
        for offset in (0, 32, 68):
            other = expected[:offset] + bytes([expected[offset] ^ 1]) + expected[offset + 1:]
            with self.subTest(statement_offset=offset), self.assertRaises(ScriptError):
                evaluate(bind, [other, bytes(public)])
        for offset in (1, 760, 792, 880, 888):
            other = public.copy()
            other[offset] ^= 1
            with self.subTest(field_offset=offset), self.assertRaises(ScriptError):
                evaluate(bind, [expected, bytes(other)])
        with self.assertRaises(ScriptError):
            evaluate(bind, [expected, bytes(public[:-4])])


if __name__ == "__main__":
    unittest.main()
