"""Optional v1 build_lock: round trips, legacy modules and a fixed signed spend."""
from dataclasses import replace
from hashlib import new, sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.project_contract import ContractError, ProjectContract

ROOT = Path(__file__).resolve().parents[1]
R1 = ROOT / 'projects/p2pkh-r1/versions/v0.6.0/contract'
COUNTER = ROOT / 'projects/pels-counter/versions/v0.1.0/contract'


def open_package(directory):
    path = directory / 'manifest.json'
    return ProjectContract(path, sha256(path.read_bytes()).hexdigest())


@unittest.skipUnless(os.environ.get('GO') and shutil.which('node'), 'requires GO and node')
class BuildLockTests(unittest.TestCase):
    def test_optional_r1_build_and_fixed_spend(self):
        with TemporaryDirectory() as scratch:
            target = Path(scratch) / 'contract'
            subprocess.run([sys.executable, 'tools/build_project_contract.py', 'p2pkh-r1', str(target)],
                           cwd=ROOT, check=True, capture_output=True, text=True)
            host = open_package(target)
            template = 'p2pkh-r1@0.6.0'
            receipt = json.loads((R1 / 'receipt.json').read_text())
            keys = [bytes.fromhex(receipt['public_key']), bytes.fromhex(
                '046b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296'
                '4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5')]
            self.assertEqual(host.build_lock(template, {'owner_hash160': '00' * 20}), host.template)
            locks = []
            for key in keys:
                owner = new('ripemd160', sha256(key).digest()).hexdigest()
                lock = host.build_lock(template, {'owner_hash160': owner})
                parent = Transaction((Input(bytes(32), 0),), (Output(10000, lock),))
                self.assertEqual(host.recognize(parent, 0, key), {'status':'Match', 'parameters':owner})
                locks.append(lock)
            self.assertNotEqual(locks[0], locks[1])
            for request, status in (({'template':'wrong', 'params':{'owner_hash160':'00'*20}}, 'UnknownTemplate'),
                                    ({'template':template, 'params':{'owner_hash160':'00'}}, 'InvalidParameters'),
                                    ({'template':template, 'params':{'other':'00'*20}}, 'InvalidParameters'),
                                    ({'template':template, 'params':{'owner_hash160':123}}, 'InvalidRequest')):
                self.assertEqual(host.call('build_lock', request)['status'], status)
            for legacy in (R1, COUNTER):
                with self.assertRaises(ContractError) as error:
                    open_package(legacy).build_lock(template, {'owner_hash160':'00'*20})
                self.assertEqual(error.exception.status, 'UnsupportedCapability')
            # A manifest declaration cannot manufacture an export in a legacy module.
            legacy_copy = Path(scratch) / 'old-claimed'
            shutil.copytree(R1, legacy_copy)
            manifest = legacy_copy / 'manifest.json'
            metadata = json.loads(manifest.read_text())
            metadata['optional_exports'] = ['build_lock']
            manifest.write_text(json.dumps(metadata))
            with self.assertRaises(ContractError) as unavailable:
                open_package(legacy_copy).build_lock(template, {'owner_hash160':'00'*20})
            self.assertEqual(unavailable.exception.status, 'UnsupportedCapability')
            row = receipt['steps'][0]
            parent = Transaction.parse(bytes.fromhex(row['parent_tx']))
            signed = Transaction.parse(bytes.fromhex(row['raw_tx']))
            self.assertEqual(locks[0], parent.outputs[0].script)
            parent = replace(parent, outputs=(replace(parent.outputs[0], script=locks[0]),))
            unsigned = signed.with_script(0, b'')
            prepared = host.prepare(parent, unsigned, 0, 'ordinary-all', keys[0])
            pushes = list(script_listing(signed.inputs[0].script))
            signature = pushes[2]['data_hex']
            request = {**host.request(parent, unsigned, 0, 'ordinary-all', keys[0]),
                       'prepared':prepared, 'authorizations':[signature]}
            result = host.call('assemble_unlock', request)
            self.assertEqual(result['status'], 'Assembled')
            self.assertEqual(bytes.fromhex(result['unlock']), signed.inputs[0].script)
            self.assertEqual(chain_metadata()['commit'], CONTEXT_PIN)
            validate_at_heights(signed, (parent,), spend_height=receipt['spend_height'],
                                activation_height=receipt['activation_height'], utxo_heights=(receipt['utxo_height'],))
            altered = dict(request, prepared=dict(prepared, digest='00'*32))
            self.assertEqual(host.call('assemble_unlock', altered)['status'], 'CandidateMismatch')
            old_r1 = open_package(R1)
            self.assertEqual(old_r1.recognize(parent, 0, keys[0])['status'], 'Match')
            old_prepared = old_r1.prepare(parent, unsigned, 0, 'ordinary-all', keys[0])
            old_request = {**old_r1.request(parent, unsigned, 0, 'ordinary-all', keys[0]),
                           'prepared': old_prepared, 'authorizations':[signature]}
            self.assertEqual(bytes.fromhex(old_r1.call('assemble_unlock', old_request)['unlock']),
                             signed.inputs[0].script)
            counter = open_package(COUNTER)
            counter_receipt = json.loads((COUNTER / 'receipt.json').read_text())
            for step in counter_receipt['steps']:
                counter_parent = Transaction.parse(bytes.fromhex(step['parent_tx']))
                counter_signed = Transaction.parse(bytes.fromhex(step['raw_tx']))
                counter_unsigned = counter_signed.with_script(0, b'')
                self.assertEqual(counter.recognize(counter_parent, 0)['status'], 'Match')
                counter_prepared = counter.prepare(counter_parent, counter_unsigned, 0, 'advance')
                counter_request = {**counter.request(counter_parent, counter_unsigned, 0, 'advance'),
                                   'prepared': counter_prepared, 'authorizations': []}
                self.assertEqual(bytes.fromhex(counter.call('assemble_unlock', counter_request)['unlock']),
                                 counter_signed.inputs[0].script)


if __name__ == '__main__':
    unittest.main()
