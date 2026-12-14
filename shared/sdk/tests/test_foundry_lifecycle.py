from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock

from shared.token_foundry import (
    AcceptedOutput, Adapter, AdapterPin, Inclusion, Operation, Phase, ReceiptEvidence,
    UnsupportedCapability,
)


FIRST = AdapterPin("sample-one", "01" * 32, "02" * 32)
SECOND = AdapterPin("sample-two", "03" * 32, "04" * 32)
CANDIDATE = b"frozen inert candidate"
DIGEST = sha256(CANDIDATE).hexdigest()
OUTPUT = AcceptedOutput("05" * 32 + ":1", "06" * 32, FIRST.profile_sha256)


class LifecycleTests(TestCase):
    def test_transaction_phases_preserve_native_material_and_bind_the_candidate(self):
        for pin in (FIRST, SECOND):
            for operation in (Operation.ISSUE, Operation.TRANSFER, Operation.BURN,
                              Operation.FREEZE, Operation.UNFREEZE, Operation.SEIZE):
                with self.subTest(protocol=pin.protocol, operation=operation):
                    native_request = {"digest": b"native digest", "sighash": b"native mode"}
                    prepare = Mock(return_value={"candidate": CANDIDATE, "signing": native_request})
                    assemble = Mock(return_value={"candidate_sha256": DIGEST, "transaction": b"assembled inert bytes",
                                                  "native": b"native evidence"})
                    adapter = Adapter(pin, pin, {(operation, Phase.PREPARE): prepare,
                                                 (operation, Phase.ASSEMBLE): assemble})
                    request = {"units": 7}
                    prepared = adapter.prepare_transaction(operation, request)
                    prepare.assert_called_once_with(request)
                    self.assertEqual((prepared.pin, prepared.operation, prepared.candidate_sha256),
                                     (pin, operation, DIGEST))
                    self.assertIs(prepared.original["signing"], native_request)

                    approvals = {"local_ref": "inert approval"}
                    assembled = adapter.assemble_transaction(prepared, approvals)
                    assemble.assert_called_once_with({"candidate": CANDIDATE, "approvals": approvals})
                    self.assertEqual(assembled.transaction, b"assembled inert bytes")
                    self.assertIs(assembled.preparation, prepared)
                    self.assertEqual(assembled.original["native"], b"native evidence")

    def test_mismatched_pin_or_candidate_fails(self):
        prepare = Mock(return_value={"candidate": CANDIDATE})
        assemble = Mock(return_value={"candidate_sha256": "00" * 32, "transaction": b"inert"})
        handlers = {(Operation.ISSUE, Phase.PREPARE): prepare, (Operation.ISSUE, Phase.ASSEMBLE): assemble}
        adapter = Adapter(FIRST, FIRST, handlers)
        prepared = adapter.prepare_transaction("issue", {})
        with self.assertRaisesRegex(ValueError, "different adapter pin"):
            Adapter(SECOND, SECOND, handlers).assemble_transaction(prepared, {})
        assemble.assert_not_called()
        with self.assertRaisesRegex(ValueError, "different candidate"):
            adapter.assemble_transaction(prepared, {})

    def test_missing_capabilities_and_legacy_dispatch(self):
        legacy = {"signing": []}
        handler = Mock(return_value=legacy)
        adapter = Adapter(FIRST, FIRST, {(Operation.ISSUE, Phase.PREPARE): handler})
        with self.assertRaises(UnsupportedCapability):
            adapter.prepare_transaction("burn", {})
        handler.assert_not_called()
        self.assertIs(adapter.dispatch("issue", "prepare", {}), legacy)
        with self.assertRaisesRegex(TypeError, "candidate bytes"):
            adapter.prepare_transaction("issue", {})

    def test_receive_and_verify_require_the_exact_output_and_units(self):
        evidence = {"receipt": b"inert receipt"}
        receipt = ReceiptEvidence(OUTPUT.outpoint, provenance="proof", inclusion=Inclusion("inert merkle", 2),
                                  output_sha256=OUTPUT.output_sha256, units=7)
        verify = Mock(return_value=receipt)
        adapter = Adapter(FIRST, FIRST, {(Operation.RECEIVE, Phase.VALIDATE): verify,
                                         (Operation.VERIFY, Phase.VALIDATE): verify})
        for operation in ("receive", "verify"):
            with self.subTest(operation=operation):
                self.assertIs(adapter.validate_receipt(operation, OUTPUT, evidence, expected_units=7), receipt)
                verify.assert_called_with({"output": OUTPUT, "evidence": evidence})
        self.assertIsNone(receipt.spend)
        with self.assertRaisesRegex(ValueError, "expected units"):
            adapter.validate_receipt("receive", OUTPUT, evidence, expected_units=8)
        wrong_output = AcceptedOutput(OUTPUT.outpoint, "07" * 32, FIRST.profile_sha256)
        with self.assertRaisesRegex(ValueError, "selected output"):
            adapter.validate_receipt("verify", wrong_output, evidence)
        wrong_vout = AcceptedOutput(OUTPUT.outpoint[:-1] + "2", OUTPUT.output_sha256, FIRST.profile_sha256)
        with self.assertRaisesRegex(ValueError, "selected output"):
            adapter.validate_receipt("verify", wrong_vout, evidence)
        verify.reset_mock()
        wrong_profile = AcceptedOutput(OUTPUT.outpoint, OUTPUT.output_sha256, SECOND.profile_sha256)
        with self.assertRaisesRegex(ValueError, "different profile"):
            adapter.validate_receipt("verify", wrong_profile, evidence)
        verify.assert_not_called()
