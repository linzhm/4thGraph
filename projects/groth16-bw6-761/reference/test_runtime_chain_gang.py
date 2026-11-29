"""Runtime-statement regression fixtures for the BW6-761 residue verifier."""

from functools import cache
import unittest

from build import PROJECT, RESIDUE_PROFILE, compile_template, digest
from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import push
from prepare_residue import prepare, read_helper
from replay import DEFAULT_FIXTURES, chain_check, check, make_transactions, mutate_coordinate, read_json


RELEASE = PROJECT / "versions/v0.5.0"
BUNDLE = RELEASE / "contract"


def scalar_bytes(value):
    return value.to_bytes(48, "little")


class RuntimeChainGangTests(unittest.TestCase):
    node = None

    @classmethod
    def setUpClass(cls):
        engine = chain_metadata()
        if engine["commit"] != CONTEXT_PIN:
            raise RuntimeError(f"chain-gang at {CONTEXT_PIN} is required, found {engine}")
        descriptor = read_json(BUNDLE / "descriptor.json")
        cls.lock = (BUNDLE / "template.script").read_bytes()
        check("residue profile", descriptor["profile"], RESIDUE_PROFILE)
        check("exact lock digest", digest(cls.lock), descriptor["script_sha256"])
        for value in (9, 16):
            spec = read_json(DEFAULT_FIXTURES / f"public-{value}.json")
            check("fixture statement", int(spec["public_input"], 16), value)
            check("fixture VK", spec["verification_key"], descriptor["verification_key"])
        cls.p = int(descriptor["base_field_modulus"], 16)
        cls.r = int(descriptor["scalar_field_modulus"], 16)
        cls.helper = read_helper(BUNDLE)
        cls.proofs = {name: bytes.fromhex(raw) for name, raw in read_json(DEFAULT_FIXTURES / "proofs.json").items()}

    @classmethod
    @cache
    def witness_fields(cls, statement, proof_name):
        scalar, proof = scalar_bytes(statement), cls.proofs[proof_name]
        return scalar, proof, prepare(cls.helper, scalar, proof)

    def assert_spend(self, name, unlock, accepted, *, lock=None):
        lock = self.lock if lock is None else lock
        parent, spend = make_transactions(lock, unlock, bytes.fromhex(digest(name.encode())))
        rejection = chain_check(parent, spend)
        self.assertEqual(rejection is None, accepted, f"{name}: {rejection or 'unexpected acceptance'}")
        if self.node is not None:
            self.assertEqual(self.node.verdicts(spend, [parent], timeout_us=8_000_000), [accepted], name)
        return parent, spend

    def assert_rejected_payloads(self, cases):
        for name, payload in cases.items():
            with self.subTest(case=name):
                self.assert_spend(name, push(payload), False)

    def test_runtime_values_share_one_lock(self):
        funding_ids, witnesses = set(), set()
        for value, proof in ((9, "public-9"), (16, "public-16"), (9, "public-9-second")):
            with self.subTest(public_input=value, proof=proof):
                unlock = push(b"".join(self.witness_fields(value, proof)))
                parent, spend = self.assert_spend(proof, unlock, True)
                self.assertEqual(parent.outputs[0].script, self.lock)
                self.assertLess(len(parent.serialize()) + len(spend.serialize()), 500_000)
                funding_ids.add(parent.txid())
                witnesses.add(unlock)
        self.assertEqual((len(funding_ids), len(witnesses)), (3, 3))

    def test_recomputed_residue_cannot_change_the_statement_or_proof(self):
        for value, proof in ((9, "public-16"), (16, "public-9"), (9, "other-vk"), (9, "wrong-c")):
            with self.subTest(public_input=value, proof=proof):
                unlock = push(b"".join(self.witness_fields(value, proof)))
                self.assert_spend(f"{value}-with-{proof}", unlock, False)

    def test_scalar_alias_is_rejected(self):
        _, proof, residue = self.witness_fields(9, "public-9")
        self.assert_rejected_payloads({
            # This fixture retains a proof and residue for the same field element.
            "r-plus-valid-scalar": scalar_bytes(self.r + 9) + proof + residue,
            "scalar-high-sign-bit": scalar_bytes((1 << 383) | 9) + proof + residue,
        })

    def test_exact_arity_width_and_stack_shape(self):
        scalar, proof, residue = self.witness_fields(9, "public-9")
        self.assert_rejected_payloads({
            "missing-scalar": proof + residue,
            "short-scalar": scalar[:-1] + proof + residue,
            "two-scalars": scalar + scalar_bytes(16) + proof + residue,
        })
        self.assert_spend("split-payload", push(scalar) + push(proof + residue), False)
        self.assert_spend("missing-push", b"", False)

    def test_proof_field_and_subgroups(self):
        scalar, proof, residue = self.witness_fields(9, "public-9")
        x = int.from_bytes(proof[:96], "little")
        malformed = {
            "proof-coordinate-plus-p": mutate_coordinate(proof, 0, x + self.p),
            "g1-infinity": mutate_coordinate(mutate_coordinate(proof, 0, 0), 1, 0),
            "g1-order-two": mutate_coordinate(mutate_coordinate(proof, 0, 1), 1, 0),
            "g2-order-three": mutate_coordinate(mutate_coordinate(proof, 2, 0), 3, 2),
            "g2-off-curve": mutate_coordinate(mutate_coordinate(proof, 2, 0), 3, 1),
        }
        self.assert_rejected_payloads({name: scalar + raw + residue for name, raw in malformed.items()})

    def test_missing_or_invalid_residue(self):
        scalar, proof, residue = self.witness_fields(9, "public-9")
        _, _, other_residue = self.witness_fields(16, "public-16")
        first = int.from_bytes(residue[:96], "little")
        malformed = {
            "missing-residue": b"",
            "truncated-residue": residue[:-1],
            "zero-residue": bytes(576),
            "residue-coefficient-plus-p": mutate_coordinate(residue, 0, first + self.p),
            "residue-from-other-statement": other_residue,
            "in-range-changed-residue": mutate_coordinate(residue, 0, (first + 1) % self.p),
        }
        self.assert_rejected_payloads({name: scalar + proof + raw for name, raw in malformed.items()})

    def test_equivalent_residue_representative(self):
        scalar, proof, residue = self.witness_fields(9, "public-9")
        # A nonzero base-field multiplier preserves the residue class in Fp6*/Fp3*.
        scaled = b"".join(
            ((2 * int.from_bytes(residue[i:i + 96], "little")) % self.p).to_bytes(96, "little")
            for i in range(0, len(residue), 96)
        )
        self.assertNotEqual(scaled, residue)
        self.assert_spend("equivalent-residue", push(scalar + proof + scaled), True)

    def test_legacy_witness_codec_remains_distinct(self):
        scalar, proof, residue = self.witness_fields(9, "public-9")
        legacy = (PROJECT / "versions/v0.4.0/contract/template.script").read_bytes()
        self.assert_spend("legacy-witness", push(scalar + proof), True, lock=legacy)
        self.assert_spend("residue-witness-on-legacy-lock", push(scalar + proof + residue), False, lock=legacy)

    def test_valid_scalar_at_zero_and_highest_bit_under_independent_vk(self):
        fixture = read_json(RELEASE / "fixtures/runtime-boundary-proofs.json")
        spec = fixture["template_input"]
        self.assertNotEqual(spec["verification_key"], read_json(BUNDLE / "descriptor.json")["verification_key"])
        artifacts = {}
        lock, descriptor, _ = compile_template(spec, extra_artifacts=artifacts)
        self.assertEqual(descriptor["template_id"], fixture["template_id"])
        self.assertEqual(digest(lock), fixture["script_sha256"])
        helper = artifacts["prepare-residue.script"], self.p
        for name, value in (("public-0", 0), ("public-top-bit", 1 << 376)):
            with self.subTest(public_input=name):
                vector = fixture["statements"][name]
                self.assertEqual(vector["public_input"], scalar_bytes(value).hex())
                scalar, proof = bytes.fromhex(vector["public_input"]), bytes.fromhex(vector["proof"])
                residue = prepare(helper, scalar, proof)
                self.assert_spend(name, push(scalar + proof + residue), True, lock=lock)
                if value == 0:
                    self.assert_spend("r-as-zero-alias", push(scalar_bytes(self.r) + proof + residue), False, lock=lock)


if __name__ == "__main__":
    unittest.main()
