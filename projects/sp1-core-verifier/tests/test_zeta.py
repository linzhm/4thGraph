"""Test the zeta transcript and local cumulative sum for both pinned receipts."""

from hashlib import sha256
import json
from unittest import TestCase

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import push
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.verification.stark.cli import script_verdict

from measure_pass_matrix import fixture, transaction_sizes
from verify import (
    ACCEPTANCE,
    INDEPENDENT_PUBLIC,
    MODULUS,
    PREFIX_PACKET_BYTES,
    RAW_PUBLIC_SIZE,
    ZETA,
    ZETA_SOURCE,
    change_field,
    emit_zeta,
    encode_zeta_export,
    measure_zeta,
    replace_field,
)


class CoreZetaTests(TestCase):
    @classmethod
    def setUpClass(cls):
        profile, cls.order, original, _ = fixture()
        independent = json.loads((ACCEPTANCE / "independent-host-oracle.json").read_bytes())
        cls.profiles = {"n10": profile, "n11": {**profile, "public_values_hex": INDEPENDENT_PUBLIC}}
        cls.alpha = {"n10": original, "n11": independent}
        cls.zeta = json.loads((ZETA / "host-zeta.json").read_bytes())
        cls.builder = ScriptBuilder(ZETA_SOURCE.read_text(), source_path=ZETA_SOURCE)
        cls.record = json.loads((ZETA / "shared-replay.json").read_bytes())
        cls.inputs = {name: encode_zeta_export(p, cls.order, cls.alpha[name], cls.zeta[name])
                      for name, p in cls.profiles.items()}

    def test_zeta_coefficients_lock_bytes_witness_and_stack(self):
        for name, (packet, args) in self.inputs.items():
            with self.subTest(statement=name):
                lock = emit_zeta(self.builder, args, 15)
                measured = measure_zeta(self.builder, lock, packet, args, 15)
                archived = self.record["zeta_measurements"][f"mask15-{name}"]
                self.assertEqual(measured, {key: archived[key] for key in measured})
                transcript = self.zeta[name]["zeta_transcript"]
                self.assertEqual(measured["zeta_coefficients"], transcript["zeta_coefficients"])
                self.assertEqual(len(packet), 2252)
                self.assertEqual(sha256(push(packet)).hexdigest(), measured["unlock_sha256"])
                case = self.record["cases"][f"mask15-{name}-with-{name}"]
                sizes = transaction_sizes(lock, push(packet))
                self.assertEqual(sizes["locking_transaction_bytes"], case["parent_bytes"])
                self.assertEqual(sizes["spending_transaction_bytes"], case["spend_bytes"])

    def test_receipt_and_public_values_must_match_across_host_exports(self):
        for key in ("receipt_sha256", "public_values_hex"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "must use the same"):
                other = {**self.zeta["n10"], key: self.zeta["n11"][key]}
                encode_zeta_export(self.profiles["n10"], self.order, self.alpha["n10"], other)

    def test_swapped_public_statement_commitment_and_zeta(self):
        for name, other in (("n10", "n11"), ("n11", "n10")):
            with self.subTest(statement=name):
                packet, args = self.inputs[name]
                other_packet, other_args = self.inputs[other]
                lock = emit_zeta(self.builder, args, 15)
                self.assertFalse(script_verdict(lock, push(other_packet)))
                self.assertFalse(script_verdict(lock, push(packet[:-32] + other_packet[-32:])))
                self.assertFalse(script_verdict(lock, push(replace_field(packet, len(packet) - 32, MODULUS))))
                self.assertFalse(script_verdict(emit_zeta(self.builder, (*args[:-1], other_args[-1]), 15), push(packet)))

    def test_local_lookup_sum_rejects_a_nonzero_coordinate_before_the_transcript(self):
        gate = self.builder.emit("sp1-core-check-local-sum", b"")
        offset = PREFIX_PACKET_BYTES + 32 - RAW_PUBLIC_SIZE
        for name, (packet, _) in self.inputs.items():
            with self.subTest(statement=name):
                fields_only = packet[RAW_PUBLIC_SIZE:]
                self.assertEqual(evaluate(gate, [fields_only]), ([fields_only], []))
                with self.assertRaises(ScriptError):
                    evaluate(gate, [change_field(fields_only, offset)])
