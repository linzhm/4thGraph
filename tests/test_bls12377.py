"""Targeted checks of the new curve parameters, residue predicate and canonical format."""

from dataclasses import replace
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path
from random import Random
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import asm, encode_num
from fourthgraph.workflow.project_contract import ContractError, ProjectContract
from fourthgraph.verification.bls12377.build import (
    COMPACT_STACK, FUSED_PUBLIC_FP2_BITS, HOMOGENEOUS_PAIRED, HOMOGENEOUS_ZERO_ROUNDS, JACOBIAN, PUBLIC_COMPACT,
    PUBLIC_FUSED, SOURCE_ORDER, ZERO_ROUND_FP2_BITS, CompactPublicStages377, PublicStages377, Stages377,
    compile_public_template, compile_template,
)
from fourthgraph.verification.bls12377.field import (
    AUTO_FP2, DIRECT_CROSS_PRODUCTS, HOST, KARATSUBA, Q, R, SEED, PSI_X, PSI_Y, ScriptField377, Tower377,
    fp2_formula,
)
from fourthgraph.verification.bls12377.template import (
    FIELD_BYTES, G1, MAX_PUBLIC_INPUTS, PACKET_BYTES, SCALAR_BYTES, canonical_json, encode_limbs, linear_combination,
    public_arity, public_proof_packet, read_key, read_proof, read_public,
)


PROJECT = Path(__file__).resolve().parents[1] / "projects/groth16-bls12-377"
SHARED_RUNTIME = PROJECT.parents[1] / "src/fourthgraph/workflow/contract_runtime.mjs"


class BLS12377Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = (PROJECT / "versions/v0.1.0/fixture.json").read_bytes()
        cls.fixture = json.loads(raw)["bls12_377"]

    def test_replay_requires_explicit_bundle_approval(self):
        launcher = PROJECT / "reference/replay_public.py"
        with TemporaryDirectory() as directory:
            output = Path(directory) / "replay"
            bundle = PROJECT / "versions/v0.6.0/contract-fused"
            cases = (
                (("--bundle", str(bundle)), "--bundle and --approved-manifest-sha256 must be supplied together"),
                (("--approved-manifest-sha256", "00" * 32), "--bundle and --approved-manifest-sha256 must be supplied together"),
                (("--legacy", "--project-abi"), "not allowed with argument"),
            )
            for arguments, diagnostic in cases:
                with self.subTest(arguments=arguments):
                    result = subprocess.run(
                        [sys.executable, str(launcher), "--output", str(output), *arguments],
                        capture_output=True, text=True, timeout=15,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(diagnostic, result.stderr)
                    self.assertFalse(output.exists())

    def test_archived_project_abi_is_not_a_canonical_bundle(self):
        history = PROJECT / "versions/v0.6.0/project-abi-v1"
        index = json.loads((history / "index.json").read_bytes())
        with TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.json"
            for arity in ("1", "5"):
                with self.subTest(arity=arity):
                    profile = index["profiles"][arity]
                    archive = history / profile["archive"]
                    self.assertEqual(sha256(archive.read_bytes()).hexdigest(), profile["archive_sha256"])
                    with ZipFile(archive) as bundle:
                        manifest.write_bytes(bundle.read("manifest.json"))
                    with self.assertRaises(ContractError) as failure:
                        ProjectContract(manifest, profile["manifest_sha256"])
                    self.assertEqual(failure.exception.status, "UnsupportedABI")

    @unittest.skipUnless(shutil.which("node"), "requires Node WASI")
    def test_archived_legacy_reactor_requires_the_project_runner(self):
        bundle = PROJECT / "versions/v0.6.0/contract-fused"
        manifest = json.loads((bundle / "manifest.json").read_bytes())
        module = manifest["module"]
        descriptor = json.loads((bundle / "template.json").read_bytes())
        params = {name: descriptor[name] for name in ("profile", "template_id", "vk_sha256")}

        def call(runner, operation, request):
            return subprocess.run(
                ["node", "--no-warnings", str(runner), str(bundle / module["file"]), module["sha256"], operation],
                input=canonical_json(request), capture_output=True, timeout=15,
            )

        direct = call(PROJECT / "reference/legacy_runtime.mjs", "construct_lock", params)
        self.assertEqual(direct.returncode, 0, direct.stderr.decode())
        response = json.loads(direct.stdout)
        self.assertEqual(response["status"], "Constructed")
        self.assertEqual(bytes.fromhex(response["lock"]), (bundle / "template.script").read_bytes())
        shared = call(SHARED_RUNTIME, "recognize", {})
        self.assertNotEqual(shared.returncode, 0)
        self.assertIn(b"missing required contract ABI export", shared.stderr)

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

    def test_fused_zero_round_agrees_with_individually_reduced_products(self):
        formula = fp2_formula((PROJECT / "forth/fp2-paired.fth").read_bytes(), input_bits=ZERO_ROUND_FP2_BITS)
        field = ScriptField377(23, formula, compact=True)
        tower = Tower377(field, sparse=True, defer_reductions=True, mul2_kernel=field.multiply2)
        *limbs, scalar = field.graph.inputs
        pairs = tuple(zip(limbs[::2], limbs[1::2], strict=True))
        accumulator = pairs[:3], pairs[3:6]
        proof_line = pairs[6:9]
        delta_line = ((scalar, 0), *pairs[9:])
        fused = tower.square_mul_line_pair(accumulator, proof_line, delta_line)
        separate = tower.mul_line(tower.mul_line(tower.square12(accumulator), proof_line), delta_line)
        field.all(field.equal(a, b) for a, b in zip(
            chain.from_iterable(chain.from_iterable(fused)),
            chain.from_iterable(chain.from_iterable(separate)),
            strict=True,
        ))
        script = field.compile(compact=True) + asm("OP_1")

        rng = Random(377)
        limits = [Q] * 12 + [3 * Q**2] * 6 + [Q**2] * 4 + [Q]
        edge = [bound - 1 if i % 2 else 1 - bound for i, bound in enumerate(limits)]
        vectors = [[0] * len(limits), edge]
        vectors.extend([rng.randrange(1 - bound, bound) for bound in limits] for _ in range(8))
        for values in vectors:
            self.assertEqual(evaluate(script, list(map(encode_num, values))), ([b"\x01"], []))

    def test_normalization_scales_every_d_twist_coefficient(self):
        point = (3, 5)
        for line in (((11, 0), (13, 17)), ((11, 7), (13, 17))):
            intercept, slope, factor = HOST.normalize_fixed_line(line)
            original = HOST.evaluated_line(point, *line)
            scaled = HOST.evaluated_line(point, intercept, slope, (factor, 0))
            self.assertEqual(scaled, tuple(HOST.scale2(pair, factor) for pair in original))
            self.assertEqual(intercept[1], int(line[0][1] != 0))
            self.assertNotEqual(factor, 0)

    def test_fused_public_lines_match_separately_reduced_products(self):
        formula = fp2_formula((PROJECT / "forth/fp2-paired.fth").read_bytes(), input_bits=FUSED_PUBLIC_FP2_BITS)
        field = ScriptField377(28, formula, compact=True)
        tower = Tower377(field, sparse=True, defer_reductions=True,
                         mul2_kernel=field.multiply2, direct_lines=True)
        inputs = field.graph.inputs
        pairs = tuple(zip(inputs[:12:2], inputs[1:12:2], strict=True))
        accumulator = pairs[:3], pairs[3:]
        proof = inputs[12:14], inputs[14:16], inputs[16:18]
        delta = (inputs[18], 0), inputs[19:21], inputs[21:23]
        gamma = (inputs[23], 0), inputs[24:26], inputs[26:28]
        for square in (False, True):
            expected = tower.square12(accumulator) if square else accumulator
            for line in (proof, delta, gamma):
                expected = tower.mul_line(expected, line)
            fused = tower.mul_line_triple(accumulator, proof, delta, gamma, square=square)
            field.all(field.equal(a, b) for a, b in zip(
                chain.from_iterable(chain.from_iterable(fused)),
                chain.from_iterable(chain.from_iterable(expected)), strict=True,
            ))
        script = field.compile(compact=True) + asm("OP_1")
        rng = Random(377)
        limits = [Q] * 12 + [3 * Q**2] * 6 + [Q**2] * 10
        edge = [bound - 1 if i % 2 else 1 - bound for i, bound in enumerate(limits)]
        vectors = [edge, [0] * len(limits)]
        vectors.extend([rng.randrange(1 - bound, bound) for bound in limits] for _ in range(8))
        for values in vectors:
            self.assertEqual(evaluate(script, list(map(encode_num, values))), ([b"\x01"], []))

    def test_rebuild_archived_arithmetic_plans_byte_for_byte(self):
        key = read_key(canonical_json(self.fixture["vk"]))
        public = read_public(canonical_json(self.fixture["target"]["public"]))
        source = PROJECT / "forth/verifier.fth"
        releases = (
            (JACOBIAN, KARATSUBA, COMPACT_STACK, "0.1.0", "contract"),
            (HOMOGENEOUS_PAIRED, KARATSUBA, COMPACT_STACK, "0.2.0", "contract"),
            (HOMOGENEOUS_PAIRED, AUTO_FP2, COMPACT_STACK, "0.3.0", "contract"),
            (HOMOGENEOUS_ZERO_ROUNDS, AUTO_FP2, COMPACT_STACK, "0.4.0", "contract"),
            (HOMOGENEOUS_ZERO_ROUNDS, AUTO_FP2, SOURCE_ORDER, "0.4.0", "contract-source-order"),
        )
        for miller, fp2, schedule, version, artifact in releases:
            with self.subTest(version=version, schedule=schedule):
                lock, descriptor = compile_template(
                    key, public, source, miller_kernel=miller, fp2_kernel=fp2, stack_schedule=schedule,
                )
                contract = PROJECT / "versions" / f"v{version}" / artifact
                self.assertEqual(lock, (contract / "template.script").read_bytes())
                self.assertEqual(descriptor, json.loads((contract / "template.json").read_bytes()))

    def test_forced_and_auto_expansion_agree_for_the_fixed_fixture(self):
        key = read_key(canonical_json(self.fixture["vk"]))
        public = read_public(canonical_json(self.fixture["target"]["public"]))
        _, forced = compile_template(key, public, PROJECT / "forth/verifier.fth",
                                     miller_kernel=HOMOGENEOUS_PAIRED, fp2_kernel=DIRECT_CROSS_PRODUCTS)
        archived = json.loads((PROJECT / "versions/v0.3.0/contract/template.json").read_bytes())
        self.assertEqual(forced["body_sha256"], archived["body_sha256"])
        self.assertEqual(forced["forth_sha256"], archived["forth_sha256"])
        self.assertGreater(archived["fp2_choices"][DIRECT_CROSS_PRODUCTS], 0)

    def test_public_profile_rebuilds_and_authenticates_both_fixture_statements(self):
        key = read_key(canonical_json(self.fixture["vk"]))
        script, descriptor = compile_public_template(key, PROJECT / "forth/verifier-public.fth")
        release = PROJECT / "versions/v0.5.0"
        self.assertEqual(script, (release / "contract/template.script").read_bytes())
        self.assertEqual(descriptor, json.loads((release / "contract/template.json").read_bytes()))
        packets = []
        for name in ("target", "other_statement"):
            case = self.fixture[name]
            public = read_public(canonical_json(case["public"]))
            proof = read_proof(canonical_json(case["proof"]))
            packet = public_proof_packet(key, public, proof)
            self.assertEqual(packet, (release / f"{name}.packet").read_bytes())
            self.assertEqual(evaluate(script, [packet]), ([b"\x01"], []))
            packets.append(packet)
        first, second = packets
        with self.assertRaises(ScriptError):
            evaluate(script, [first[:PACKET_BYTES] + second[PACKET_BYTES:]])

    def test_public_profile_reuses_one_lock_for_real_multi_input_proofs(self):
        evidence = PROJECT / "versions/v0.5.0/arity-evidence"
        fixture = json.loads((evidence / "five-input-fixture.json").read_bytes())["bls12_377"]
        key = read_key(canonical_json(fixture["vk"]))
        script, descriptor = compile_public_template(key, PROJECT / "forth/verifier-public.fth")
        recorded = json.loads((evidence / "five-input-regtest.json").read_bytes())
        self.assertEqual(descriptor, recorded["template"])
        self.assertEqual(descriptor["public_arity"], 5)
        for name in ("target", "other_statement"):
            case = fixture[name]
            values = read_public(canonical_json(case["public"]))
            proof = read_proof(canonical_json(case["proof"]))
            packet = public_proof_packet(key, values, proof)
            self.assertEqual(evaluate(script, [packet]), ([b"\x01"], []))

            # Give the reordered values their correct affine claim to reach the pairing check.
            reordered = (values[1], values[0], *values[2:])
            claim = linear_combination(key, reordered)
            scalars = b"".join(value.to_bytes(SCALAR_BYTES, "little") for value in reordered)
            with self.assertRaises(ScriptError):
                evaluate(script, [packet[:PACKET_BYTES] + encode_limbs(claim) + scalars])

    def test_rebuild_optimized_public_bundle_locks(self):
        evidence = PROJECT / "versions/v0.5.0/arity-evidence"
        fixture = json.loads((evidence / "five-input-fixture.json").read_bytes())["bls12_377"]
        key = read_key(canonical_json(fixture["vk"]))
        release = PROJECT / "versions/v0.6.0"
        for plan, folder in ((PUBLIC_COMPACT, "contract"), (PUBLIC_FUSED, "contract-fused")):
            with self.subTest(plan=plan):
                script, descriptor = compile_public_template(key, PROJECT / "forth/verifier-public.fth", plan=plan)
                self.assertEqual(script, (release / folder / "template.script").read_bytes())
                self.assertEqual(descriptor, json.loads((release / folder / "template.json").read_bytes()))
                for name in ("target", "other_statement"):
                    self.assertEqual(evaluate(script, [(release / f"{name}.packet").read_bytes()]), ([b"\x01"], []))

    def test_public_msm_enforces_slot_order_range_and_identity(self):
        key = read_key(canonical_json(self.fixture["vk"]))
        key = replace(key, ic=(None, key.ic[1], key.alpha))
        formula = fp2_formula((PROJECT / "forth/fp2-paired.fth").read_bytes())
        stages = PublicStages377(key, None, formula, compact=True)
        stages.check_public(None)
        script = stages.compile(compact=True)

        def packet(claim, values):
            return (bytes(PACKET_BYTES) + encode_limbs((0, 0) if claim is None else claim)
                    + b"".join(value.to_bytes(SCALAR_BYTES, "little") for value in values))

        values = (R - 1, 1)
        claim = linear_combination(key, values)
        self.assertIsNotNone(claim)
        for data in (packet(claim, values), packet(None, (0, 0))):
            self.assertEqual(evaluate(script, [data]), ([b"\x01"], []))
        for data in (packet(claim, values[::-1]), packet(claim, (R, 1)), packet(None, values),
                     packet(claim, (0, 0)), packet(claim, (1,))):
            with self.subTest(data=data[-2*SCALAR_BYTES:].hex()), self.assertRaises(ScriptError):
                evaluate(script, [data])

    def test_optimized_msm_carries_through_the_full_scalar_range(self):
        key = read_key(canonical_json(self.fixture["vk"]))
        base, other = key.ic[1], key.alpha
        key = replace(key, ic=(G1.add_host(base, G1.negate(other)), base, other))
        formula = fp2_formula((PROJECT / "forth/fp2-paired.fth").read_bytes())
        stages = CompactPublicStages377(key, None, formula, compact=True)
        stages.check_public(None)
        script = stages.compile(compact=True)
        rng = Random(377)
        values = [(0, 0), (1, 1), (R - 1, 1), (1, R - 1), (R - 1, R - 1)]
        values.extend((rng.randrange(R), rng.randrange(R)) for _ in range(8))
        self.assertIsNone(linear_combination(key, (R - 1, 1)))
        for signals in values:
            claim = linear_combination(key, signals) or (0, 0)
            scalars = b"".join(value.to_bytes(SCALAR_BYTES, "little") for value in signals)
            self.assertEqual(evaluate(script, [bytes(PACKET_BYTES) + encode_limbs(claim) + scalars]), ([b"\x01"], []))
            wrong_claim = ((claim[0] + 1) % Q, claim[1])
            with self.assertRaises(ScriptError):
                evaluate(script, [bytes(PACKET_BYTES) + encode_limbs(wrong_claim) + scalars])

    def test_public_profile_requires_bounded_arity_and_live_ic_terms(self):
        key = read_key(canonical_json(self.fixture["vk"]))
        self.assertEqual(public_arity(replace(key, ic=(key.ic[0],) + (key.ic[1],) * MAX_PUBLIC_INPUTS)), MAX_PUBLIC_INPUTS)
        for ic in ((key.ic[0],), (key.ic[0], None), key.ic + (key.ic[1],) * MAX_PUBLIC_INPUTS):
            with self.assertRaises(ValueError):
                public_arity(replace(key, ic=ic))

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
