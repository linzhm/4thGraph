"""Check payment-series construction without invoking the proof backend or node."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.bsv.engine import CONTEXT_PIN
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Outpoint, Transaction, hash256, preimage_all

from contract import open_token_lock, proof_field_hash
from lifecycle import PAYMENT_SERIES, Demo
from prover import Build, ProofMaterial, ProofTools, _limbs


def _setup(*, output, tools, public_key, policy_digest, companion_sats):
    output.mkdir()
    (output / "colorroot_spend_view.TEST-ONLY.vk.json").write_text("{}", encoding="utf-8")
    lock = asm("OP_1")
    code = push(public_key) + asm("OP_CHECKSIGVERIFY")
    return Build(output, tools, policy_digest, companion_sats, lock, code, proof_field_hash(lock))


def _proof(build, draft, companion, *, label):
    view = preimage_all(draft, len(draft.inputs) - 1, companion.output.value, build.script_code)
    return ProofMaterial(view, push(label.encode()), _limbs(build.policy_digest + hash256(view)), "fixture")


def _record(demo, label, tx, parents, *, expected_inputs=None, **fields):
    demo._record(tx)
    if expected_inputs is None:
        demo.cases[label] = {"txid": tx.txid(), **fields}


class PaymentSeriesTests(unittest.TestCase):
    def test_five_exact_repayments_with_fresh_funding_under_both_profiles(self):
        for batched in (False, True):
            with self.subTest(batched=batched), TemporaryDirectory() as directory:
                output = Path(directory)
                tools = ProofTools(output, output, output, output, output)
                with (patch.dict(os.environ, {}, clear=True),
                      patch("lifecycle.chain_metadata", return_value={"commit": CONTEXT_PIN}),
                      patch("lifecycle.setup", _setup), patch.object(Build, "prove", _proof),
                      patch.object(Demo, "_check", _record), patch.object(Demo, "_check_received")):
                    demo = Demo(output, tools, batch_verifier=batched)
                    demo.run(payment_series=True)

                report = json.loads((output / "report.json").read_bytes())
                cases = report["cases"]
                self.assertFalse(set(cases).intersection(("split", "left", "right", "merge")))
                current = Outpoint(bytes.fromhex(cases["issuance"]["txid"])[::-1], 0)
                fees, verifiers = set(), []
                for label, owner in zip(PAYMENT_SERIES, ("bob", "alice", "bob", "alice", "bob"), strict=True):
                    tx = Transaction.parse(bytes.fromhex(demo.transactions[cases[label]["txid"]]))
                    self.assertEqual(len(tx.inputs), 3)
                    self.assertEqual(Outpoint(tx.inputs[0].txid, tx.inputs[0].vout), current)
                    self.assertTrue(all(txin.script for txin in tx.inputs))
                    fees.add(Outpoint(tx.inputs[1].txid, tx.inputs[1].vout))
                    verifiers.append(Outpoint(tx.inputs[2].txid, tx.inputs[2].vout))
                    token = open_token_lock(demo.contract, tx.outputs[0])
                    self.assertEqual((token.sats, token.owner_key), (10_000, demo.keys.public[owner]))
                    self.assertEqual(tx.outputs[1].value, 750_000)
                    current = Outpoint(tx.txid_wire(), 0)
                self.assertEqual(report["terminal"], {"outpoint": current.text(), "colored_sats": 10_000})
                self.assertEqual(len(fees), 5)
                self.assertEqual(len(set(verifiers)), 5)
                if batched:
                    self.assertEqual(len(demo.batch_verifier_tx.outputs), 6)
                    self.assertEqual(verifiers, [Outpoint(demo.batch_verifier_tx.txid_wire(), slot) for slot in range(5)])
                else:
                    self.assertEqual([point.vout for point in verifiers], [0] * 5)
                    self.assertEqual(len({point.txid for point in verifiers}), 5)


if __name__ == "__main__":
    unittest.main()
