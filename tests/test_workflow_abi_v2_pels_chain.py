"""Independently validate the v2 WASM PELS counter output and continuation."""
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_forkid

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / 'projects/pels-counter/versions/v0.1.0/contract/template.script'
PROFILE = '4thgraph.pels-counter-published/1'


def deps_available():
    if not os.environ.get('GO') or not shutil.which('node'):
        return False
    try:
        return chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


def tx_json(tx):
    return {'version': tx.version,
            'inputs': [{'outpoint': item.outpoint().hex(), 'script': item.script.hex(),
                        'sequence': item.sequence} for item in tx.inputs],
            'outputs': [{'amount': item.value, 'lock': item.script.hex()} for item in tx.outputs],
            'locktime': tx.locktime}


@unittest.skipUnless(deps_available(), 'requires GO, node and pinned chain-gang')
class WorkflowV2PelsChainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.module = Path(cls.temp.name) / 'workflow.wasm'
        environment = dict(os.environ, GOOS='wasip1', GOARCH='wasm', CGO_ENABLED='0',
                           GOTOOLCHAIN='local', GOWORK='off', GOPROXY='off')
        subprocess.run([os.environ['GO'], 'build', '-trimpath', '-buildvcs=false',
                        '-buildmode=c-shared', '-o', str(cls.module),
                        str(ROOT / 'projects/workflow-examples/wasm-abi-v2/main.go')],
                       cwd=ROOT / 'sdk/go', env=environment, check=True, capture_output=True)
        cls.digest = sha256(cls.module.read_bytes()).hexdigest()
        cls.node = (Node(os.environ['REGTEST_URL'], os.environ['REGTEST_COOKIE'])
                    if os.environ.get('SCRIPT_LAB_REGTEST_PROFILE') else None)

    def invoke(self, entry, request):
        result = subprocess.run(['node', str(ROOT / 'src/fourthgraph/workflow/contract_runtime_v2.mjs'),
                                 str(self.module), self.digest, entry], input=json.dumps(request), text=True,
                                capture_output=True, check=True)
        return json.loads(result.stdout)

    def chain_valid(self, tx, parent):
        validate_at_heights(tx, (parent,), spend_height=4, activation_height=2, utxo_heights=(3,))
        if self.node:
            self.assertEqual(self.node.verdicts(tx, (parent,), spend_height=4,
                             activation_height=2, utxo_heights=(3,)), [True])

    def chain_rejected(self, tx, parent):
        with self.assertRaises(ValueError) as error:
            validate_at_heights(tx, (parent,), spend_height=4, activation_height=2, utxo_heights=(3,))
        self.assertTrue(is_chain_gang_script_rejection(error.exception), str(error.exception))
        if self.node:
            self.assertEqual(self.node.verdicts(tx, (parent,), spend_height=4,
                             activation_height=2, utxo_heights=(3,)), [False])

    def test_v2_pels_wasm_real_successors_and_wrong_state(self):
        # Exercise u32 wrap, not just the zero-state example.
        initial = (1 << 32) - 1
        instance = self.invoke('prepare', {'profile': PROFILE, 'operation': 'instantiate',
                                           'state': initial, 'amount': 100_000})
        self.assertEqual(instance['status'], 'Template', instance)
        result = instance['template']
        lock = bytes.fromhex(result['script_hex'])
        published = TEMPLATE.read_bytes()
        self.assertEqual(lock[0], 5)
        self.assertEqual(lock[1:6], initial.to_bytes(5, 'little'))
        self.assertEqual(lock[6:], published[6:])
        self.assertEqual(result['code_sha256'], sha256(published[7:]).hexdigest())
        self.assertEqual(result['amount'], 100_000)
        parent = Transaction((Input(bytes([0x71]) * 32, 0),), (Output(100_000, lock),), version=2)
        continuation = {'stage': 'start'}
        for current, following in ((initial, 0), (0, 1)):
            request = {'profile': PROFILE, 'operation': 'spend', 'continuation': continuation,
                       'parent': tx_json(parent), 'vout': 0, 'sequence': 0xffffffff, 'locktime': 0}
            ready = self.invoke('prepare', request)
            self.assertEqual(ready['status'], 'Prepared', ready)
            prepared = ready['prepared']
            self.assertEqual(prepared['current_state'], current)
            self.assertEqual(prepared['next_state'], following)
            assembled = self.invoke('complete', dict(request, prepared=prepared))
            self.assertEqual(assembled['status'], 'Assembled', assembled)
            tx = Transaction.parse(bytes.fromhex(assembled['transaction_hex']))
            self.assertEqual(tx.txid_wire().hex(), assembled['txid_wire'])
            self.assertEqual(tx.inputs[0].txid, parent.txid_wire())
            self.assertEqual(tx.outputs[0].value, parent.outputs[0].value - 1000)
            self.assertEqual(tx.outputs[0].script[1:6], following.to_bytes(5, 'little'))
            self.assertEqual(tx.outputs[0].script[6:], published[6:])
            preimage = preimage_forkid(tx, 0, parent.outputs[0].value, parent.outputs[0].script[7:], 65)
            self.assertEqual(prepared['preimage'], preimage.hex())
            self.assertEqual(tx.inputs[0].script, push(preimage))
            self.chain_valid(tx, parent)

            # Bypass WASM, alter the actual output state and recompute the
            # complete preimage. The lock itself must reject this spend.
            out = tx.outputs[0]
            forged_state = (following + 1) % (1 << 32)
            forged_lock = out.script[:1] + forged_state.to_bytes(5, 'little') + out.script[6:]
            forged = replace(tx, outputs=(replace(out, script=forged_lock),)).with_script(0, b'')
            forged_preimage = preimage_forkid(forged, 0, parent.outputs[0].value,
                                              parent.outputs[0].script[7:], 65)
            self.chain_rejected(forged.with_script(0, push(forged_preimage)), parent)
            continuation = assembled['next']
            self.assertEqual(continuation, {'stage': 'advance', 'predecessor_txid_wire': tx.txid_wire().hex(),
                                             'output_indices': [0]})
            parent = tx


    @unittest.skipUnless(os.environ.get('SCRIPT_LAB_REGTEST_PROFILE'), 'requires isolated BSV regtest')
    def test_v2_pels_spends_actual_mined_utxos(self):
        from fourthgraph.benchmark.cases import native_coin
        from fourthgraph.replay.workflow import Replay
        from fourthgraph.workflow.protocol import UTXO

        self.assertEqual(self.node.call('getblockcount', []), 0)
        self.assertEqual(self.node.call('getconnectioncount', []), 0)
        runner = Replay(self.node, 0, 'chronicle-v2', int(os.environ['SCRIPT_LAB_CHRONICLE_HEIGHT']))
        amount = 1_020_000
        template = self.invoke('prepare', {'profile': PROFILE, 'operation': 'instantiate',
                                            'state': 19, 'amount': amount})
        self.assertEqual(template['status'], 'Template', template)
        lock = bytes.fromhex(template['template']['script_hex'])
        coin = native_coin('v2/pels/actual-node-funding', amount + 10_000, p2pk=True)
        bootstrap = runner.fund(1, coin=coin)
        deployment = SimpleNamespace(version=2, root=Output(amount, lock))
        parent, deployed = runner.deploy(deployment, bootstrap, 0, coin=coin)
        self.assertTrue(deployed['bsv_node']['mined'])
        continuation = {'stage': 'start'}
        for expected in (20, 21):
            request = {'profile': PROFILE, 'operation': 'spend', 'continuation': continuation,
                       'parent': tx_json(parent), 'vout': 0, 'sequence': 0xffffffff, 'locktime': 0}
            ready = self.invoke('prepare', request)
            self.assertEqual(ready['status'], 'Prepared', ready)
            assembled = self.invoke('complete', dict(request, prepared=ready['prepared']))
            self.assertEqual(assembled['status'], 'Assembled', assembled)
            tx = Transaction.parse(bytes.fromhex(assembled['transaction_hex']))
            self.assertEqual(int.from_bytes(tx.outputs[0].script[1:6], 'little'), expected)
            out = tx.outputs[0]
            forged_lock = out.script[:1] + (expected + 1).to_bytes(5, 'little') + out.script[6:]
            forged = replace(tx, outputs=(replace(out, script=forged_lock),)).with_script(0, b'')
            preimage = preimage_forkid(forged, 0, parent.outputs[0].value, parent.outputs[0].script[7:], 65)
            bad = runner.record(forged.with_script(0, push(preimage)), (UTXO(parent, 0),), expected=False)
            self.assertFalse(bad['bsv_node']['mempool'])
            self.assertFalse(bad['chain_gang']['transaction'])
            good = runner.record(tx, (UTXO(parent, 0),))
            self.assertTrue(good['bsv_node']['mempool'])
            self.assertTrue(good['bsv_node']['mined'])
            continuation = assembled['next']
            parent = tx


if __name__ == '__main__':
    unittest.main()
