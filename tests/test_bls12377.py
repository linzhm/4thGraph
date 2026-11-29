"""Targeted checks of the new curve parameters, residue predicate and canonical format."""

import json
from pathlib import Path
import unittest

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.verification.bls12377.build import Stages377
from fourthgraph.verification.bls12377.field import Q, R, SEED, PSI_X, PSI_Y, fp2_formula
from fourthgraph.verification.bls12377.template import (
    FIELD_BYTES, canonical_json, encode_limbs, read_key, read_proof, read_public,
)


PROJECT = Path(__file__).resolve().parents[1] / "projects/groth16-bls12-377"


class BLS12377Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = (PROJECT / "versions/v0.1.0/fixture.json").read_bytes()
        cls.fixture = json.loads(raw)["bls12_377"]

    def test_parameters_match_gnark_crypto_v019(self):
        self.assertEqual(SEED, 9586122913090633729)
        self.assertEqual(Q, 258664426012969094010652733694893533536393512754914660539884262666720468348340822774968888139573360124440321458177)
        self.assertEqual(R, 8444461749428370424248824938781546531375899335154063827935233455917409239041)
        self.assertEqual(PSI_X, (80949648264912719408558363140637477264845294720710499478137287262712535938301461879813459410946, 0))
        self.assertEqual(PSI_Y, (216465761340224619389371505802605247630151569547285782856803747159100223055385581585702401816380679166954762214499, 0))

    def test_terminal_script_accepts_each_nonzero_coset_and_rejects_zero_and_mixed(self):
        key = read_key(canonical_json(self.fixture["vk"]))
        public = read_public(canonical_json(self.fixture["target"]["public"]))
        formula = fp2_formula((PROJECT / "forth/fp2.fth").read_bytes())
        stages = Stages377(key, public, formula, compact=True)
        _, _, _, residue = stages.read_witness()
        stages.require_fp6_coset(residue)
        script = stages.compile(compact=True)

        def packet(even, odd):
            return bytes(8 * FIELD_BYTES) + encode_limbs((even, 0, 0, 0, 0, 0, odd, 0, 0, 0, 0, 0))

        for even, odd in ((1, 0), (0, 1)):
            self.assertEqual(evaluate(script, [packet(even, odd)]), ([b"\x01"], []))
        for even, odd in ((0, 0), (1, 1)):
            with self.assertRaises(ScriptError):
                evaluate(script, [packet(even, odd)])

    def test_documents_reject_unsupported_and_noncanonical_inputs(self):
        proof = self.fixture["target"]["proof"]
        for update in ({"profile": "groth16-bls12-381"}, {"commitments": []}, {"a": ["0", str(Q)]},
                       {"a": ["00", "1"]}, {"a": [0, "1"]}, {"a": ["0", "1", "1"]}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                read_proof(canonical_json({**proof, **update}))
        for invalid in ([str(R)], ["09"], [9], ["-1"], [{"bits": 12}], [None]):
            with self.subTest(public=invalid), self.assertRaises(ValueError):
                read_public(canonical_json(invalid))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            read_proof(b'{"profile":"ignored",' + canonical_json(proof)[1:])


if __name__ == "__main__":
    unittest.main()
