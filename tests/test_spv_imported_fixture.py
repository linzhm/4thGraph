"""Compare Forth outputs with a separately imported, pinned public archive."""
from dataclasses import replace
from importlib.util import find_spec
import json
import lzma
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.transaction import Transaction
from fourthgraph.compiler.script_builder import ScriptBuilder, build_word
from fourthgraph.compiler.verifier_link import Groth16Link

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / 'projects/spv-token'
DATA = PROJECT / 'workspace/fixture-7112c52'
FIXTURES = PROJECT / 'versions/evidence-2026-11/closed-single-71774e9/forth-fixtures'


@unittest.skipUnless((DATA / 'packets.json.xz').exists(), 'run projects/spv-token/reference/import-fixture.sh')
class ImportedFixtureTests(unittest.TestCase):
    def test_locks_witnesses_and_fixed_transactions(self):
        from fourthgraph.bsv.chain_gang import validate_at_heights
        from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
        self.assertEqual(chain_metadata()['commit'], CONTEXT_PIN)
        with lzma.open(DATA / 'packets.json.xz', 'rt') as stream:
            payments = json.load(stream)['payments']
        link = Groth16Link(PROJECT / 'reference/groth16-link.json')
        verifier = ScriptBuilder.from_file(FIXTURES / 'verifier-complete.fth', vocabulary={
            'bsv-groth16-verify': build_word('script', 'script', link.append),
        }).emit('fixture-verifier-lock')
        companion = ScriptBuilder.from_file(FIXTURES / 'companion.fth').emit('fixture-companion')
        first = ScriptBuilder.from_file(FIXTURES / 'first.fth').emit('fixture-lock')
        second = ScriptBuilder.from_file(FIXTURES / 'second.fth').emit('fixture-lock')
        mint_parent = ScriptBuilder.from_file(FIXTURES / 'mint-parent.fth').emit('fixture-lock')
        with TemporaryDirectory() as temp:
            fields = Path(temp)
            env = {**os.environ, 'PYTHONPATH': str(ROOT / 'src') + os.pathsep + str(ROOT)}
            for kind in ('holder', 'verifier'):
                subprocess.run([sys.executable, str(PROJECT / f'reference/extract_{kind}_fields.py'),
                                '--output', str(fields / kind)], check=True, cwd=ROOT, env=env,
                               capture_output=True, text=True)
            for generation, token in (('1', first), ('2', second)):
                with self.subTest(generation=generation):
                    packet = payments[generation]
                    tx, *parents = [Transaction.parse(bytes.fromhex(row['raw'])) for row in packet]
                    self.assertEqual(tx.outputs[1].script, token)
                    expected_locks = (companion, verifier, mint_parent if generation == '1' else first)
                    self.assertEqual(tuple(parent.outputs[tx.inputs[i].vout].script for i, parent in enumerate(parents)), expected_locks)
                    inputs = list(tx.inputs)
                    for index, kind in ((1, 'verifier'), (2, 'holder')):
                        directory = fields / kind / generation
                        bindings = {p.stem: p.read_bytes() for p in directory.glob('*.bin')}
                        # Holder extraction uses abbreviated file names; declarations use full names.
                        if kind == 'holder':
                            bindings = {'holder-signature': bindings['signature'], 'companion-transaction': bindings['companion'],
                                        'ordered-prevouts': bindings['prevouts'], 'holder-preimage': bindings['preimage']}
                        witness = ScriptBuilder.from_file(PROJECT / f'forth/{kind}-unlock.fth', bindings=bindings).emit(f'{kind}-unlock')
                        self.assertEqual(witness, inputs[index].script)
                        inputs[index] = replace(inputs[index], script=witness)
                    actual = replace(tx, inputs=tuple(inputs))
                    self.assertEqual(actual.serialize(), bytes.fromhex(packet[0]['raw']))
                    validate_at_heights(actual, parents, spend_height=packet[0]['height'], activation_height=2,
                                        utxo_heights=tuple(row['height'] for row in packet[1:]))


if __name__ == '__main__':
    unittest.main()
