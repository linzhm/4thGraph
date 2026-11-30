"""Optional published SPV archive: current CLI source-link parity, not package ABI."""
from dataclasses import replace
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.transaction import Transaction

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = os.environ.get('HISTORICAL_SPV_ARCHIVE')
REVISION = '77c46a1f7ef81f5c9a16ac51d784abea2a16dd66'


@unittest.skipUnless(ARCHIVE, 'set HISTORICAL_SPV_ARCHIVE to the public #196 fixture directory')
class HistoricalSourceLinkTests(unittest.TestCase):
    def test_two_archived_verifier_locks_and_all_inputs(self):
        self.assertEqual(chain_metadata()['commit'], CONTEXT_PIN)
        archive = Path(ARCHIVE).resolve()
        packets = archive / 'packets.json.xz'
        key = archive / 'verification_key.json'
        self.assertEqual(sha256(packets.read_bytes()).hexdigest(), '12ddb7b0c1e443f90693c6ce2d3b40e92cfd22efbd824fcf09958e47b106009a')
        self.assertEqual(sha256(key.read_bytes()).hexdigest(), 'cc577fe717d6f62d8dffe42f23c7bd0036adc1e3109d07a69fd8f6cfabcaac6c')
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'projects/spv-token'
            source_files = ('forth/verifier-complete.fth', 'forth/verifier-wrapper.fth', 'forth/companion-lock.fth',
                            'forth/token-lock.fth', 'reference/groth16-link.json',
                            'versions/evidence-2026-11/closed-single-71774e9/forth-fixtures/verifier-complete.fth')
            for relative in source_files:
                path = dest / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(subprocess.check_output(['git', '-C', str(ROOT), 'show',
                    f'{REVISION}:projects/spv-token/{relative}']))
            config_path = dest / 'reference/groth16-link.json'
            config = json.loads(config_path.read_bytes())
            config['source'] = str(ROOT / 'projects/groth16-bls12-381/forth/verifier.fth')
            config['verification_key'] = str(key)
            config_path.write_text(json.dumps(config))
            source = dest / source_files[-1]
            command = [sys.executable, '-m', 'fourthgraph.cli', 'build', str(source), '--kind', 'script-builder',
                       '--entry', 'fixture-verifier-lock', '--link-groth16', str(config_path)]
            output = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=True)
            artifact = json.loads(output.stdout)['artifact']
            lock = bytes.fromhex(artifact['script_hex'])
            self.assertEqual(len(lock), 256635)
            self.assertEqual(artifact['script_sha256'], '11b872cde0956baa4caed7282f4c1e74eb5e050cb8c5660d08d90c899e3c8478')
            with lzma.open(packets, 'rt') as stream:
                payments = json.load(stream)['payments']
            for generation in ('1', '2'):
                rows = payments[generation]
                tx, *parents = [Transaction.parse(bytes.fromhex(row['raw'])) for row in rows]
                self.assertEqual(parents[1].outputs[tx.inputs[1].vout].script, lock)
                parent = parents[1]
                outputs = list(parent.outputs)
                outputs[tx.inputs[1].vout] = replace(outputs[tx.inputs[1].vout], script=lock)
                parents[1] = replace(parent, outputs=tuple(outputs))
                validate_at_heights(tx, parents, spend_height=rows[0]['height'], activation_height=2,
                                    utxo_heights=tuple(row['height'] for row in rows[1:]))


if __name__ == '__main__':
    unittest.main()
