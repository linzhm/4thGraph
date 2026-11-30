"""Package link uses the existing approved v1 artifacts, never a host verdict."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.project_contract import ProjectContract

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / 'projects/groth16-bls12-377/versions/v0.6.0'
APPROVED = '5c16e1ddded670a8b63173f87ce2cc52b33d0e0ef19910eb4a4b0c7dfa382f7d'


class VerifierPackageLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.dir = Path(cls.temp.name)
        with ZipFile(RELEASE / 'project-abi-v1/five-input.zip') as archive:
            archive.extractall(cls.dir)
        cls.config = {'manifest': 'manifest.json', 'manifest_sha256': APPROVED,
                      'curve': 'bls12-377', 'vk_sha256': 'a66e51b4538f9372a570018b001045595286f40167e77c985478a6667fbcb752',
                      'script_era': 'chronicle', 'public_arity': 5, 'public_codec': 'unsigned-fr-le32'}
        (cls.dir / 'link.json').write_text(json.dumps(cls.config))
        (cls.dir / 'demo.fth').write_text(': demo ( -- script ) bsv-empty bsv-groth16-verify ;\n')

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def cli(self, source=None, config=None, output=None):
        args = [sys.executable, '-m', 'fourthgraph.cli', 'build', str(source or self.dir / 'demo.fth'),
                               '--kind', 'script-builder', '--entry', 'demo', '--link-verifier-package',
                               str(config or self.dir / 'link.json')]
        if output is not None:
            args += ['--package-output', str(output)]
        return subprocess.run(args, cwd=ROOT, text=True, capture_output=True)

    def test_same_build_and_v1_wasm_replay(self):
        self.assertEqual(chain_metadata()['commit'], CONTEXT_PIN)
        first, second = self.cli(output=self.dir / 'out-a'), self.cli(output=self.dir / 'out-b')
        self.assertEqual((first.returncode, second.returncode), (0, 0), first.stdout + first.stderr)
        a, b = json.loads(first.stdout), json.loads(second.stdout)
        self.assertEqual(a, b)
        lock = bytes.fromhex(a['artifact']['script_hex'])
        self.assertEqual(lock, (self.dir / 'template.script').read_bytes())
        self.assertEqual(a['details']['linked_groth16']['manifest_sha256'], APPROVED)
        for name in ('manifest.json', 'template.script', 'template.asm', 'template.json', 'verifier.wasm', 'cases.json'):
            self.assertEqual((self.dir / 'out-a' / name).read_bytes(), (self.dir / 'out-b' / name).read_bytes())
        host = ProjectContract(self.dir / 'out-a' / 'manifest.json', APPROVED)
        identity = host.package['profile'] + '@' + host.package['template_version']
        self.assertEqual(host.build_lock(identity, {}), lock)
        parent = Transaction((Input(bytes([42])*32, 0),), (Output(2000, lock),))
        draft = Transaction((Input(parent.txid_wire(), 0),), (Output(1000, asm('OP_1')),))
        self.assertEqual(host.recognize(parent, 0)['status'], 'Match')
        prepared = host.prepare(parent, draft, 0, 'verify')
        for name in ('target', 'other_statement'):
            packet = (RELEASE / (name + '.packet')).read_bytes()
            req = {**host.request(parent, draft, 0, 'verify'), 'prepared': prepared, 'authorizations': [packet.hex()]}
            result = host.call('assemble_unlock', req)
            self.assertEqual(result['status'], 'Assembled')
            witness = bytes.fromhex(result['unlock'])
            self.assertEqual(witness, push(packet))
            validate_at_heights(draft.with_script(0, witness), (parent,), spend_height=4,
                                activation_height=2, utxo_heights=(3,))
            truncated = {**req, 'authorizations': [packet[:-1].hex()]}
            self.assertEqual(host.call('assemble_unlock', truncated)['status'], 'InvalidWitnessEncoding')
            changed_packet = packet[:-1] + bytes([packet[-1] ^ 1])
            changed_result = host.call('assemble_unlock', {**req, 'authorizations': [changed_packet.hex()]})
            if changed_result['status'] == 'Assembled':
                with self.assertRaises(ValueError) as failure:
                    validate_at_heights(draft.with_script(0, bytes.fromhex(changed_result['unlock'])), (parent,),
                                        spend_height=4, activation_height=2, utxo_heights=(3,))
                self.assertTrue(is_chain_gang_script_rejection(failure.exception))
            else:
                self.assertEqual(changed_result['status'], 'InvalidWitnessEncoding')
            changed = dict(prepared, candidate='00' * 32)
            self.assertEqual(host.call('assemble_unlock', {**req, 'prepared': changed})['status'], 'CandidateMismatch')

    def test_one_input_uses_same_entry_and_v1_lock_builder(self):
        one = self.dir / 'one'
        one.mkdir()
        with ZipFile(RELEASE / 'project-abi-v1/one-input.zip') as archive:
            archive.extractall(one)
        index = json.loads((RELEASE / 'project-abi-v1/index.json').read_bytes())
        config = {**self.config, 'manifest': str(one / 'manifest.json'),
                  'manifest_sha256': index['profiles']['1']['manifest_sha256'],
                  'vk_sha256': 'cbc1161963a8a7ea98b7cab0fca5fb23faab419d36867b6e0680a68ea65b2d1b',
                  'public_arity': 1}
        path = self.dir / 'one-link.json'
        path.write_text(json.dumps(config))
        result = self.cli(config=path, output=self.dir / 'out-one')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lock = bytes.fromhex(json.loads(result.stdout)['artifact']['script_hex'])
        host = ProjectContract(self.dir / 'out-one/manifest.json', config['manifest_sha256'])
        identity = host.package['profile'] + '@' + host.package['template_version']
        self.assertEqual(host.build_lock(identity, {}), lock)
        self.assertEqual(len(lock), 270152)

    def test_changed_artifact_and_descriptor_commitment_fail(self):
        copied = self.dir / 'mutated'
        copied.mkdir()
        for name in ('manifest.json', 'template.script', 'template.asm', 'template.json', 'verifier.wasm', 'cases.json'):
            shutil.copyfile(self.dir / name, copied / name)
        descriptor = json.loads((copied / 'template.json').read_bytes())
        descriptor['miller_kernel'] = 'different-kernel'
        changed = (json.dumps(descriptor, sort_keys=True, separators=(',', ':')) + '\n').encode()
        (copied / 'template.json').write_bytes(changed)
        manifest = json.loads((copied / 'manifest.json').read_bytes())
        manifest['template']['bytes'] = len(changed)
        manifest['template']['sha256'] = sha256(changed).hexdigest()
        raw = (json.dumps(manifest, sort_keys=True, separators=(',', ':')) + '\n').encode()
        (copied / 'manifest.json').write_bytes(raw)
        config = {**self.config, 'manifest': str(copied / 'manifest.json'),
                  'manifest_sha256': sha256(raw).hexdigest()}
        path = self.dir / 'altered-config.json'
        path.write_text(json.dumps(config))
        result = self.cli(config=path)
        self.assertNotEqual(result.returncode, 0)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt['status'], 'failed')
        self.assertIn('descriptor commitment mismatch', receipt['diagnostic']['message'])

    def test_incompatible_claims_and_wrappers_fail(self):
        for field, wrong in (('manifest_sha256', '00'*32), ('vk_sha256', '00'*32), ('curve', 'bls12-381'),
                             ('public_arity', 1), ('public_codec', 'bad'), ('script_era', 'genesis')):
            with self.subTest(field=field):
                path = self.dir / ('bad-' + field + '.json')
                path.write_text(json.dumps({**self.config, field: wrong}))
                result = self.cli(config=path)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(json.loads(result.stdout)['status'], 'failed')
        occupied = self.dir / 'occupied'
        occupied.mkdir()
        self.assertNotEqual(self.cli(output=occupied).returncode, 0)
        source = self.dir / 'wrapper.fth'
        source.write_text(': demo ( -- script ) bsv-empty op-nop bsv-groth16-verify ;\n')
        failed_output = self.dir / 'rejected-output'
        self.assertNotEqual(self.cli(source=source, output=failed_output).returncode, 0)
        self.assertFalse(failed_output.exists())


if __name__ == '__main__':
    unittest.main()
