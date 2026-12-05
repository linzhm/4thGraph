"""Neutral host-routing controls. No proof engine or key is under test."""

from dataclasses import replace
import unittest

from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction

from fourthgraph.verification.detached_receipt import (
    Claim, Receipt, RecipientPolicy, verify_handoff,
)


def outpoint(byte, vout=0):
    return Outpoint(bytes.fromhex(byte * 64), vout)


def transaction(inputs):
    return Transaction(tuple(Input(parent.txid, parent.vout) for parent in inputs),
                       (Output(300, b"slot-zero"), Output(400, b"slot-one")))


class DetachedReceiptTest(unittest.TestCase):
    def invoke(self, recipient, inputs, proof, *, modify=lambda receipt: receipt, verify=True):
        calls = []
        parents = tuple(enumerate(inputs))

        def inert(claim, original, opening):
            calls.append((claim, original, opening))
            if isinstance(verify, Exception):
                raise verify
            return verify

        policy = RecipientPolicy(
            "neutral-host-control", "inert-no-proof-engine", "0" * 64,
            (0, 1), recipient, 64, 64, "fixture", inert,
        )
        if verify is None:
            policy = replace(policy, verify=None)
        receipt = modify(Receipt(policy.profile_id, parents, recipient, proof, b"inert opening"))
        report = verify_handoff(
            "recipient-" + recipient.txid.hex()[:8], policy, receipt,
            transaction=transaction(inputs),
        )
        return report, calls

    def test_two_calls_need_only_their_own_current_hop(self):
        first_inputs = (outpoint("1"), outpoint("2"))
        first = Outpoint(transaction(first_inputs).txid_wire(), 1)
        second_inputs = (first, outpoint("3"))
        second = Outpoint(transaction(second_inputs).txid_wire(), 0)
        for recipient, inputs, proof in (
            (first, first_inputs, b"first inert"),
            (second, second_inputs, b"second inert"),
        ):
            report, calls = self.invoke(recipient, inputs, proof)
            expected = Claim(tuple(enumerate(inputs)), recipient, transaction(inputs).outputs[recipient.vout])
            self.assertEqual(calls, [(expected, proof, b"inert opening")])
            self.assertIs(calls[0][1], proof)
            self.assertEqual((report.proof_status, report.reason), ("unavailable", "fixture_accepted"))
            self.assertEqual(report.verifier_scope, "fixture")
            self.assertEqual(report.verifier_build, "inert-no-proof-engine")
            self.assertEqual(report.renewal, "not_run")
            self.assertEqual(report.script_execution, "not_run")
            self.assertEqual(report.chain_observation, "not_run")

    def test_refuses_wrong_metadata_before_verifier(self):
        inputs = (outpoint("1"), outpoint("2"))
        recipient = Outpoint(transaction(inputs).txid_wire(), 1)
        for change, reason in (
            (lambda _: None, "missing_receipt"),
            (lambda r: replace(r, profile_id="other"), "profile_mismatch"),
            (lambda r: replace(r, output=outpoint("a")), "output_mismatch"),
            (lambda r: replace(r, parents=tuple(reversed(r.parents))), "parent_mismatch"),
            (lambda r: replace(r, proof=b"x" * 65), "proof_size"),
            (lambda r: replace(r, opening=b""), "opening_size"),
        ):
            with self.subTest(reason=reason):
                report, calls = self.invoke(recipient, inputs, b"inert", modify=change)
                self.assertEqual((report.proof_status, report.reason), ("rejected", reason))
                self.assertEqual(calls, [])

    def test_unavailable_is_not_verified_or_a_proof_rejection(self):
        inputs = (outpoint("1"), outpoint("2"))
        report, calls = self.invoke(Outpoint(transaction(inputs).txid_wire(), 0), inputs, b"inert", verify=None)
        self.assertEqual((report.proof_status, report.reason), ("unavailable", "verifier_unavailable"))
        self.assertEqual(calls, [])

    def test_verifier_refusal_is_reported(self):
        inputs = (outpoint("1"), outpoint("2"))
        report, calls = self.invoke(Outpoint(transaction(inputs).txid_wire(), 0), inputs, b"inert", verify=False)
        self.assertEqual((report.proof_status, report.reason), ("unavailable", "fixture_refused"))
        self.assertEqual(len(calls), 1)

    def test_engine_errors_are_not_proof_verdicts(self):
        inputs = (outpoint("1"), outpoint("2"))
        report, calls = self.invoke(
            Outpoint(transaction(inputs).txid_wire(), 0),
            inputs, b"inert", verify=RuntimeError("not a verdict"),
        )
        self.assertEqual((report.proof_status, report.reason), ("unavailable", "verifier_error"))
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
