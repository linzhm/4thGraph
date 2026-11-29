"""Generic ScriptBuilder/Groth16 composition, independent of Token contracts."""
from contextlib import redirect_stderr
from hashlib import sha256
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.bsv.script import asm
from fourthgraph.compiler.script_builder import ScriptBuilder, build_word, main as script_build
from fourthgraph.compiler.verifier_link import Groth16Link
from fourthgraph.verification.bls12381.build import ArithmeticPlan, ForthVerifier
from fourthgraph.verification.bls12381.verifier import input_sources

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'projects/groth16-bls12-381/forth/verifier.fth'
FP2_SOURCE = ROOT / 'src/fourthgraph/stdlib/bls12-381-fp2.fth'
FIXTURE = ROOT / 'projects/proof-counter/versions/v0.1.0/bls12381-counter.json'


class VerifierLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        folder = Path(cls.temp.name)
        key = json.dumps(json.loads(FIXTURE.read_text())['verification_key']).encode()
        cls.key = folder / 'key.json'
        cls.key.write_bytes(key)
        source = SOURCE.read_bytes()
        verifier = ForthVerifier(key, source, source_path=SOURCE, entry='verify-proof',
                                 script_era='chronicle', witness_layout='projective-cofactor',
                                 plan=ArithmeticPlan(miller_kernel='direct-projective', msm='signed-radix4',
                                                     msm_table='deferred-doubling-slopes',
                                                     miller_reductions='split-chord-residue',
                                                     g1_reductions='paired-doubles', compact_booleans=True))
        cls.config = {
            'source': str(SOURCE), 'source_sha256': sha256(source).hexdigest(),
            'libraries': {item.name: item.sha256 for item in verifier.libraries},
            'fp2_kernel_sha256': sha256(FP2_SOURCE.read_bytes()).hexdigest(),
            'entry': 'verify-proof', 'verification_key': str(cls.key),
            'verification_key_sha256': sha256(key).hexdigest(),
            'public_inputs': [{'bits': 32}, {'bits': 1}, {'bits': 32}, {'bits': 2}, {'bits': 2}],
            'script_era': 'chronicle', 'witness_layout': 'projective-cofactor',
            'arithmetic_plan': {'miller_kernel': 'direct-projective', 'msm': 'signed-radix4',
                                'msm_table': 'deferred-doubling-slopes', 'miller_reductions': 'split-chord-residue',
                                'g1_reductions': 'paired-doubles', 'compact_booleans': True},
        }
        cls.path = folder / 'link.json'
        cls.path.write_text(json.dumps(cls.config))
        cls.verifier = verifier
        cls.wrapper = ': demo ( -- script ) bsv-empty op-nop bsv-groth16-verify op-verify op-1 ;\n'

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_generic_forth_builder_keeps_backend_boundaries_and_bytes(self):
        link = Groth16Link(self.path)
        builder = ScriptBuilder(self.wrapper, vocabulary={
            'bsv-groth16-verify': build_word('script', 'script', link.append),
        })
        with patch('fourthgraph.verification.bls12381.field.files', side_effect=AssertionError('Fp2 source reloaded')):
            compiled = builder.emit('demo')
        component = self.verifier.compile(input_sources(json.dumps(self.config['public_inputs'])), compact=True)
        self.assertEqual(compiled, asm('OP_NOP') + component + asm('OP_VERIFY OP_1'))
        self.assertEqual(link.describe()['script_sha256'], sha256(component).hexdigest())
        self.assertEqual(link.describe()['fp2_kernel_sha256'], self.config['fp2_kernel_sha256'])
        self.assertTrue(link.used)

    @unittest.skipUnless(find_spec('tx_engine'), 'requires chain-gang')
    def test_composed_non_token_fixture_executes_and_rejects_changed_public_input(self):
        from tests.bls12381.test_backend import check_spend, spend_fixture

        link = Groth16Link(self.path)
        builder = ScriptBuilder(self.wrapper, vocabulary={
            'bsv-groth16-verify': build_word('script', 'script', link.append),
        })
        lock = builder.emit('demo')
        sample = json.loads(FIXTURE.read_text())['wrap']
        signals = tuple(map(int, sample['public']))
        witness = self.verifier.witness(signals, json.dumps(sample['proof']),
                                        sources=input_sources(json.dumps(self.config['public_inputs'])))
        check_spend(*spend_fixture(lock, witness))
        changed = witness[:-1] + bytes([witness[-1] ^ 1])
        with self.assertRaises(ValueError):
            check_spend(*spend_fixture(lock, changed))

    def test_configuration_rejects_unpinned_material_and_wrong_input_count(self):
        for change, message in (({'source_sha256': '0' * 64}, 'source SHA256'),
                                ({'verification_key_sha256': '0' * 64}, 'key SHA256'),
                                ({'libraries': {}}, 'library SHA256'),
                                ({'fp2_kernel_sha256': '0' * 64}, 'Fp2 kernel SHA256'),
                                ({'public_inputs': [{'bits': 2}]}, 'public sources')):
            with self.subTest(change=change):
                path = self.path.parent / 'invalid.json'
                path.write_text(json.dumps({**self.config, **change}))
                with self.assertRaisesRegex(ValueError, message):
                    Groth16Link(path)

    def test_missing_fp2_digest_is_rejected(self):
        config = self.config.copy()
        del config['fp2_kernel_sha256']
        path = self.path.parent / 'unpinned-fp2.json'
        path.write_text(json.dumps(config))
        with self.assertRaisesRegex(ValueError, 'fp2_kernel_sha256'):
            Groth16Link(path)

    def test_changed_fp2_source_is_rejected(self):
        replacement = self.path.parent / FP2_SOURCE.name
        replacement.write_bytes(FP2_SOURCE.read_bytes() + b'\n')
        source = self.path.parent / 'linked.fth'
        source.write_text(self.wrapper)
        output = self.path.parent / 'linked.script'
        stderr = StringIO()
        with patch('fourthgraph.verification.bls12381.field.files', return_value=replacement.parent):
            with redirect_stderr(stderr), self.assertRaises(SystemExit) as failure:
                script_build([str(source), '--entry', 'demo', '--link-groth16', str(self.path), '--output', str(output)])
        self.assertEqual(failure.exception.code, 2)
        self.assertIn('Fp2 kernel SHA256 does not match', stderr.getvalue())
        self.assertFalse(output.exists())

    def test_build_time_link_rejects_bytes_instead_of_script(self):
        link = Groth16Link(self.path)
        with self.assertRaisesRegex(ValueError, "expected stack suffix.*script"):
            ScriptBuilder(': invalid ( -- script ) bytes-hex 00 bsv-groth16-verify ;',
                          vocabulary={'bsv-groth16-verify': build_word('script', 'script', link.append)})
        self.assertFalse(link.used)

    def test_capabilities_exposes_the_optional_link(self):
        result = subprocess.run([sys.executable, '-m', 'fourthgraph.workflow.protocol', '--capabilities'],
                                cwd=ROOT, text=True, capture_output=True, check=True)
        entry = json.loads(result.stdout)['script_build']['linked_backends']['bls12-381-groth16']
        self.assertEqual(entry['option'], '--link-groth16')
        self.assertEqual(entry['effect'], '( script -- script )')

    def test_missing_link_and_unused_link_fail_closed(self):
        with self.assertRaisesRegex(ValueError, 'bsv-groth16-verify'):
            ScriptBuilder(self.wrapper)
        source = self.path.parent / 'unused.fth'
        source.write_text(': demo ( -- script ) bsv-empty op-1 ;\n')
        out = self.path.parent / 'unused.script'
        result = subprocess.run([sys.executable, '-m', 'fourthgraph.workflow.protocol', 'script-build', str(source),
                                 '--entry', 'demo', '--link-groth16', str(self.path), '--output', str(out)],
                                cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not used', result.stderr)
        self.assertFalse(out.exists())

    def test_discarded_or_pushed_verifier_is_not_a_linked_script(self):
        from fourthgraph.bsv.script import push

        link = Groth16Link(self.path)
        verifier = link.append(b'')
        self.assertTrue(link.in_script(asm('OP_NOP') + verifier))
        self.assertFalse(link.in_script(push(verifier) + asm('OP_DROP OP_1')))
        source = self.path.parent / 'discarded.fth'
        source.write_text(': demo ( -- script ) bsv-empty bsv-groth16-verify drop bsv-empty op-1 ;\n')
        out = self.path.parent / 'discarded.script'
        result = subprocess.run([sys.executable, '-m', 'fourthgraph.workflow.protocol', 'script-build', str(source),
                                 '--entry', 'demo', '--link-groth16', str(self.path), '--output', str(out)],
                                cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('not used in the emitted Script', result.stderr)
        self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
