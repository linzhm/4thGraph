"""Synthetic ancestry/coverage boundary, not a Token provenance acceptance test."""
from pathlib import Path
import unittest

from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_forkid
from fourthgraph.compiler.script_builder import ScriptBuilder

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'projects/spv-token/versions/evidence-2026-11/closed-single-71774e9/forth-fixtures/first.fth'


class SighashNoneBoundaryTests(unittest.TestCase):
    def test_same_ancestor_does_not_bind_fee_child_output(self):
        # No signatures or actual chain data: this tests only the transaction and sighash layer.
        token_shape = ScriptBuilder.from_file(FIXTURE).emit('fixture-lock')
        fee_lock = bytes.fromhex('76a914' + '11' * 20 + '88ac')
        genesis = Transaction((Input(bytes(32), 0),), (Output(2000, b'\x51'), Output(2000, fee_lock)))
        origin = genesis.txid_wire()
        issuance_branch = Transaction((Input(origin, 0),), (Output(1000, token_shape),))
        fee_branch = Transaction((Input(origin, 1),), (Output(1000, token_shape),))
        self.assertEqual(issuance_branch.inputs[0].txid, fee_branch.inputs[0].txid)
        self.assertNotEqual(issuance_branch.inputs[0].vout, fee_branch.inputs[0].vout)
        self.assertEqual(issuance_branch.outputs[0].script, fee_branch.outputs[0].script)
        different_output = Transaction(fee_branch.inputs, (Output(999, b'\x51'),), version=fee_branch.version)
        none = preimage_forkid(fee_branch, 0, 2000, fee_lock, 0x42)
        self.assertEqual(none, preimage_forkid(different_output, 0, 2000, fee_lock, 0x42))
        self.assertEqual(none[-40:-8], bytes(32))  # hashOutputs = 0 for FORKID|NONE.
        self.assertNotEqual(preimage_forkid(fee_branch, 0, 2000, fee_lock, 0x41),
                            preimage_forkid(different_output, 0, 2000, fee_lock, 0x41))

    @unittest.skip('requires an existing valid fixed SIGHASH_NONE P2PKH witness and actual asset-creation verifier')
    def test_independent_asset_provenance_boundary(self):
        """Target: valid signature, issuance accepted, fee descendant rejected by creation role."""


if __name__ == '__main__':
    unittest.main()
