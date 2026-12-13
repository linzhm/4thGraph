"""Root/OPEN API signs only a frozen candidate funded by the supplied parents."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sys
import unittest

REFERENCE = Path(__file__).resolve().parent
ROOT = REFERENCE.parents[2]
sys.path[:0] = [str(REFERENCE), str(ROOT / 'src')]
from namespace_project.root import compile_root


class RootApiTests(unittest.TestCase):
    def setUp(self):
        self.program = compile_root(chain_id=bytes(32), payout_hash=bytes(20))
        tx = self.program.pair.tx
        self.free = tx.Transaction((tx.Input(b'\x01' * 32, 0),),
                                   (tx.Output(self.program.pair.credential_amount, self.program.free_lock),))
        self.fund = tx.Transaction((tx.Input(b'\x02' * 32, 0),), (tx.Output(20_000, b'\x51'),))
        self.state = self.program.first_state(self.free, bytes(20), sha256(b'zone').digest(), 11_000)
        self.candidate = self.program.opening(self.free, self.fund, self.state)

    def test_external_signer_gets_actual_parent_and_frozen_candidate(self):
        calls = []
        def signer(parent, candidate, index, digest):
            calls.append((parent, candidate, index, digest))
            return b'\x51'
        result = self.program.opening_witness(self.candidate, self.free, self.fund, signer, self.state)
        tx = self.program.pair.tx
        expected = tx.hash256(tx.preimage_forkid(self.candidate, 1, 20_000, b'\x51', 0x41))
        self.assertEqual(calls, [(self.fund, self.candidate, 1, expected)])
        self.assertEqual(result.inputs[1].script, b'\x51')
        self.assertTrue(all(not item.script for item in self.candidate.inputs))

    def test_signer_cannot_mutate_the_caller_supplied_output_collection(self):
        outputs = list(self.candidate.outputs)
        candidate = replace(self.candidate, outputs=outputs)
        expected = tuple(outputs)
        def signer(parent, frozen, index, digest):
            outputs.clear()
            self.assertIsInstance(frozen.outputs, tuple)
            return b'\x51'
        result = self.program.opening_witness(candidate, self.free, self.fund, signer, self.state)
        self.assertEqual(result.outputs, expected)

    def test_wrong_parent_or_already_signed_candidate_never_reaches_signer(self):
        calls = []
        def signer(*args):
            calls.append(args)
            return b'\x51'
        wrong = replace(self.fund, locktime=self.fund.locktime ^ 1)
        for candidate, funding in ((self.candidate, wrong), (self.candidate.with_script(0, b'\x51'), self.fund)):
            with self.subTest(candidate=candidate, funding=funding):
                with self.assertRaises(ValueError):
                    self.program.opening_witness(candidate, self.free, funding, signer, self.state)
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
