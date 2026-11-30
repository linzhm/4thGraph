"""Generic ScriptBuilder/Groth16 composition, independent of Token contracts."""
from hashlib import sha256
from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.bsv.script import asm
from fourthgraph.compiler.script_builder import ScriptBuilder, build_word
from fourthgraph.compiler.verifier_link import Groth16Link
from fourthgraph.verification.bls12381.build import ArithmeticPlan, ForthVerifier
from fourthgraph.verification.bls12381.field import read_fp2_source
from fourthgraph.verification.bls12381.verifier import input_sources

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'projects/groth16-bls12-381/forth/verifier.fth'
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

    def test_fp2_pin_checks_the_same_source_used_for_compilation(self):
        source = read_fp2_source()
        digest = sha256(source).hexdigest()
        path = self.path.parent / 'link-pinned.json'
        path.write_text(json.dumps(dict(self.config, fp2_kernel_sha256=digest)))
        with patch('fourthgraph.compiler.verifier_link.read_fp2_source', return_value=source + b'\n'):
            with self.assertRaisesRegex(ValueError, 'Fp2 kernel SHA256'):
                Groth16Link(path)
        link = Groth16Link(path)
        inputs = input_sources(json.dumps(self.config['public_inputs']))
        component = self.verifier.compile(inputs, compact=True)
        with patch('fourthgraph.verification.bls12381.field.read_fp2_source', side_effect=AssertionError('reread')):
            self.assertEqual(link.append(b''), component)
        self.assertEqual(link.describe()['fp2_kernel_sha256'], digest)

    def test_generic_forth_builder_keeps_backend_boundaries_and_bytes(self):
        link = Groth16Link(self.path)
        builder = ScriptBuilder(self.wrapper, vocabulary={
            'bsv-groth16-verify': build_word('script', 'script', link.append),
        })
        compiled = builder.emit('demo')
        component = self.verifier.compile(input_sources(json.dumps(self.config['public_inputs'])), compact=True)
        self.assertEqual(compiled, asm('OP_NOP') + component + asm('OP_VERIFY OP_1'))
        self.assertEqual(link.describe()['script_sha256'], sha256(component).hexdigest())
        self.assertTrue(link.used)

    @unittest.skipUnless(find_spec('tx_engine'), 'requires chain-gang')
    def test_composed_non_token_fixture_executes_and_rejects_changed_public_input(self):
        from tests.bls12381.test_backend import check_spend, spend_fixture
        from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
        self.assertEqual(chain_metadata()["commit"], CONTEXT_PIN)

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

    @unittest.skipUnless(find_spec('tx_engine'), 'requires chain-gang')
    def test_public_cli_builds_composed_script_with_checked_byte_parameter(self):
        source = self.path.parent / 'bound.fth'
        source.write_text('bytes-param: tag 2 ;\n'
                          ': demo ( -- script ) bsv-empty tag bsv-push op-drop bsv-groth16-verify op-verify op-1 ;\n')
        cmd = [sys.executable, '-m', 'fourthgraph.cli', 'build', str(source), '--kind', 'script-builder',
               '--entry', 'demo', '--link-groth16', str(self.path), '--bind-bytes', 'tag=abcd']
        result = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, check=True)
        report = json.loads(result.stdout)
        lock = bytes.fromhex(report['artifact']['script_hex'])
        component = self.verifier.compile(input_sources(json.dumps(self.config['public_inputs'])), compact=True)
        from fourthgraph.bsv.script import push
        self.assertEqual(lock, push(bytes.fromhex('abcd')) + asm('OP_DROP') + component + asm('OP_VERIFY OP_1'))
        self.assertEqual(report['details']['linked_groth16']['script_sha256'], sha256(component).hexdigest())
        from tests.bls12381.test_backend import check_spend, spend_fixture
        from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
        self.assertEqual(chain_metadata()["commit"], CONTEXT_PIN)
        sample = json.loads(FIXTURE.read_text())['wrap']
        witness = self.verifier.witness(tuple(map(int, sample['public'])), json.dumps(sample['proof']),
                                        sources=input_sources(json.dumps(self.config['public_inputs'])))
        check_spend(*spend_fixture(lock, witness))
        changed = witness[:-1] + bytes([witness[-1] ^ 1])
        with self.assertRaises(ValueError):
            check_spend(*spend_fixture(lock, changed))
        for binding in ('tag=ab', 'tag=abcd --extra'):
            bad = subprocess.run(cmd[:-1] + [binding], cwd=ROOT, text=True, capture_output=True)
            self.assertNotEqual(bad.returncode, 0)

    def test_configuration_rejects_unpinned_material_and_wrong_input_count(self):
        for change, message in (({'source_sha256': '0' * 64}, 'source SHA256'),
                                ({'verification_key_sha256': '0' * 64}, 'key SHA256'),
                                ({'libraries': {}}, 'library SHA256'),
                                ({'public_inputs': [{'bits': 2}]}, 'public sources')):
            with self.subTest(change=change):
                path = self.path.parent / 'invalid.json'
                path.write_text(json.dumps({**self.config, **change}))
                with self.assertRaisesRegex(ValueError, message):
                    Groth16Link(path)

    def test_duplicate_configuration_fields_are_rejected(self):
        path = self.path.parent / 'duplicate.json'
        path.write_text('{"entry":"a","entry":"b"}')
        with self.assertRaisesRegex(ValueError, 'duplicate Groth16 link field'):
            Groth16Link(path)

    def test_invalid_verifier_entries_return_cli_diagnostics(self):
        source = self.path.parent / 'entry-check.fth'
        source.write_text(self.wrapper)
        path = self.path.parent / 'invalid-entry.json'
        cmd = [sys.executable, '-m', 'fourthgraph.cli', 'build', str(source), '--kind', 'script-builder',
               '--entry', 'demo', '--link-groth16', str(path)]
        cases = [(entry, 'invalid_request', 'entry must be a non-empty string') for entry in (None, 1, [], {}, '', ' ')]
        cases.append(('bls12-381-require-nonzero', 'compile_error', 'undefined Groth16 entry'))
        for entry, code, message in cases:
            with self.subTest(entry=entry):
                path.write_text(json.dumps({**self.config, 'entry': entry}))
                result = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stderr, '')
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt['status'], 'failed')
                self.assertEqual(receipt['diagnostic']['code'], code)
                self.assertIn(message, receipt['diagnostic']['message'])

    def test_build_time_link_rejects_bytes_instead_of_script(self):
        link = Groth16Link(self.path)
        with self.assertRaisesRegex(ValueError, "expected stack suffix.*script"):
            ScriptBuilder(': invalid ( -- script ) bytes-hex 00 bsv-groth16-verify ;',
                          vocabulary={'bsv-groth16-verify': build_word('script', 'script', link.append)})
        self.assertFalse(link.used)

    def test_missing_link_and_unused_link_fail_closed(self):
        with self.assertRaisesRegex(ValueError, 'bsv-groth16-verify'):
            ScriptBuilder(self.wrapper)
        source = self.path.parent / 'unused.fth'
        source.write_text(': demo ( -- script ) bsv-empty op-1 ;\n')
        out = self.path.parent / 'unused.script'
        result = subprocess.run([sys.executable, '-m', 'fourthgraph.cli', 'build', str(source), '--kind', 'script-builder',
                                 '--entry', 'demo', '--link-groth16', str(self.path)],
                                cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not present', result.stdout)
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
        result = subprocess.run([sys.executable, '-m', 'fourthgraph.cli', 'build', str(source), '--kind', 'script-builder',
                                 '--entry', 'demo', '--link-groth16', str(self.path)],
                                cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('not present in emitted Script', result.stdout)
        self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
