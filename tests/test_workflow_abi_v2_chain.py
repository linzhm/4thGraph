"""Independent chain-gang checks of transactions assembled by the v2 WASM demo.

The keys and parent transactions are deterministic test fixtures, never wallet funds.
"""
from copy import deepcopy
from dataclasses import replace
from hashlib import new, sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from ecdsa.util import sigencode_der_canonize

from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256, preimage_forkid
from fourthgraph.replay.workflow import TestKeys

ROOT = Path(__file__).resolve().parents[1]
PROFILE = '4thgraph.demo.p2pkh-two-step/1'


def dependencies_available():
    if not os.environ.get('GO') or not shutil.which('node'):
        return False
    try:
        return chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


def transaction_json(tx):
    return {
        'version': tx.version,
        'inputs': [{'outpoint': i.outpoint().hex(), 'script': i.script.hex(), 'sequence': i.sequence}
                   for i in tx.inputs],
        'outputs': [{'amount': o.value, 'lock': o.script.hex()} for o in tx.outputs],
        'locktime': tx.locktime,
    }


def p2pkh(public):
    digest = new('ripemd160', sha256(public).digest()).digest()
    return asm('OP_DUP OP_HASH160') + push(digest) + asm('OP_EQUALVERIFY OP_CHECKSIG')


@unittest.skipUnless(dependencies_available(), 'requires GO, node and pinned chain-gang')
class WorkflowAbiV2ChainTests(unittest.TestCase):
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
        cls.keys = TestKeys()
        cls.node = (Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
                    if os.environ.get("SCRIPT_LAB_REGTEST_PROFILE") else None)

    def invoke(self, entry, request):
        result = subprocess.run(['node', str(ROOT / 'src/fourthgraph/workflow/contract_runtime_v2.mjs'),
                                 str(self.module), self.digest, entry],
                                input=json.dumps(request), text=True, capture_output=True, check=True)
        return json.loads(result.stdout)

    def fixture(self):
        keys = self.keys.public
        parents = tuple(Transaction((Input(bytes([i + 1]) * 32, i),),
                            (Output(50_000, p2pkh(keys[name])),), version=2)
                        for i, name in enumerate(('alice', 'bob')))
        req = {'profile': PROFILE, 'continuation': {'stage': 'start'},
               'inputs': [{'parent': transaction_json(parent), 'vout': 0,
                           'pubkey': keys[name].hex(), 'sequence': 0xffffffff, 'sighash': flag}
                          for parent, name, flag in zip(parents, ('alice', 'bob'), (0xc3, 0x41), strict=True)],
               'outputs': [{'amount': 49_000, 'pubkey_hash': p2pkh(keys[name])[3:23].hex()}
                           for name in ('alice', 'bob')], 'locktime': 0}
        return req, parents

    def prepare(self, request):
        result = self.invoke('prepare', request)
        self.assertEqual(result['status'], 'Prepared', result)
        return result['prepared']

    def signature(self, digest, who):
        return self.keys.keys[who].sign_digest_deterministic(
            bytes.fromhex(digest), hashfunc=sha256, sigencode=sigencode_der_canonize).hex()

    def assemble(self, request, prepared, signatures, *, include_next=False):
        request = dict(request, prepared=prepared, authorizations=[
            {'request_id': item['request_id'], 'signature_der': signature}
            for item, signature in zip(prepared['signature_requests'], signatures, strict=True)])
        result = self.invoke('complete', request)
        self.assertEqual(result['status'], 'Assembled', result)
        raw = bytes.fromhex(result['transaction_hex'])
        tx = Transaction.parse(raw)
        self.assertEqual(tx.txid_wire().hex(), result['txid_wire'])
        return (tx, result['next']) if include_next else tx

    def check(self, tx, parents):
        validate_at_heights(tx, parents, spend_height=4, activation_height=2, utxo_heights=(3, 3))
        if self.node:
            self.assertEqual(self.node.verdicts(tx, parents, spend_height=4, activation_height=2,
                                               utxo_heights=(3, 3)), [True, True])

    def reject(self, tx, parents):
        with self.assertRaises(ValueError) as error:
            self.check(tx, parents)
        self.assertTrue(is_chain_gang_script_rejection(error.exception), str(error.exception))
        if self.node:
            verdicts = self.node.verdicts(tx, parents, spend_height=4, activation_height=2, utxo_heights=(3, 3))
            self.assertFalse(all(verdicts), verdicts)

    def test_wasm_mixed_sighashes_and_real_chain_validation(self):
        request, parents = self.fixture()
        prepared = self.prepare(request)
        items = prepared['signature_requests']
        self.assertEqual([item['sighash'] for item in items], [0xc3, 0x41])
        candidate = Transaction(
            tuple(Input(p.txid_wire(), 0) for p in parents),
            tuple(Output(row['amount'], p2pkh(self.keys.public[name]))
                  for row, name in zip(request['outputs'], ('alice', 'bob'), strict=True)), version=2)
        for index, item in enumerate(items):
            preimage = preimage_forkid(candidate, index, parents[index].outputs[0].value,
                                       parents[index].outputs[0].script, item['sighash'])
            self.assertEqual(item['preimage'], preimage.hex())
            self.assertEqual(item['digest'], hash256(preimage).hex())
        signatures = [self.signature(item['digest'], name)
                      for item, name in zip(items, ('alice', 'bob'), strict=True)]
        signed, next_continuation = self.assemble(request, prepared, signatures, include_next=True)
        self.check(signed, parents)

        # Both inputs of the second tx consume actual outputs of the first.
        # The continuation is enforced by WASM, not by the P2PKH locks.
        self.assertEqual(next_continuation, {'stage': 'advance',
                         'predecessor_txid_wire': signed.txid_wire().hex(), 'output_indices': [0, 1]})
        advance = deepcopy(request)
        advance['continuation'] = next_continuation
        for index, row in enumerate(advance['inputs']):
            row['parent'] = transaction_json(signed)
            row['vout'] = index
        for row in advance['outputs']:
            row['amount'] -= 1000
        next_prepared = self.prepare(advance)
        next_signatures = [self.signature(item['digest'], name) for item, name
                           in zip(next_prepared['signature_requests'], ('alice', 'bob'), strict=True)]
        self.check(self.assemble(advance, next_prepared, next_signatures), (signed, signed))
        wrong_advance = deepcopy(advance)
        wrong_advance['continuation']['predecessor_txid_wire'] = '00' * 32
        self.assertEqual(self.invoke('prepare', wrong_advance)['status'], 'InvalidRequest')

        # WASM assembles well-formed DER without asserting cryptographic validity.
        # Independent Script validation must reject a signature from another key.
        for index, wrong in ((0, 'bob'), (1, 'alice')):
            incorrect = signatures.copy()
            incorrect[index] = self.signature(items[index]['digest'], wrong)
            self.reject(self.assemble(request, prepared, incorrect), parents)

        # Input 0 uses SINGLE|ANYONECANPAY. Changing output 1 does not alter
        # its digest; input 1 uses ALL and must sign the changed transaction.
        changed = deepcopy(request)
        changed['outputs'][1]['amount'] -= 1
        changed_prepared = self.prepare(changed)
        changed_items = changed_prepared['signature_requests']
        self.assertEqual(items[0]['digest'], changed_items[0]['digest'])
        self.assertNotEqual(items[1]['digest'], changed_items[1]['digest'])
        changed_signatures = [signatures[0], self.signature(changed_items[1]['digest'], 'bob')]
        self.check(self.assemble(changed, changed_prepared, changed_signatures), parents)
        self.reject(self.assemble(changed, changed_prepared, signatures), parents)

        # The first output is covered by both signatures. Reusing the old
        # c3 signature after only re-signing the ALL input must fail.
        changed = deepcopy(request)
        changed['outputs'][0]['amount'] -= 1
        changed_prepared = self.prepare(changed)
        changed_items = changed_prepared['signature_requests']
        self.assertNotEqual(items[0]['digest'], changed_items[0]['digest'])
        changed_signatures = [signatures[0], self.signature(changed_items[1]['digest'], 'bob')]
        self.reject(self.assemble(changed, changed_prepared, changed_signatures), parents)
        changed_signatures[0] = self.signature(changed_items[0]['digest'], 'alice')
        self.check(self.assemble(changed, changed_prepared, changed_signatures), parents)

        # Likewise changing the other actual parent is outside c3's coverage,
        # but ALL must authenticate the new ordered input set.
        foreign = replace(parents[1], inputs=(Input(bytes([3]) * 32, 9),))
        changed = deepcopy(request)
        changed['inputs'][1]['parent'] = transaction_json(foreign)
        changed_prepared = self.prepare(changed)
        changed_items = changed_prepared['signature_requests']
        self.assertEqual(items[0]['digest'], changed_items[0]['digest'])
        self.assertNotEqual(items[1]['digest'], changed_items[1]['digest'])
        changed_signatures = [signatures[0], self.signature(changed_items[1]['digest'], 'bob')]
        self.check(self.assemble(changed, changed_prepared, changed_signatures), (parents[0], foreign))
        self.reject(self.assemble(changed, changed_prepared, signatures), (parents[0], foreign))


    def test_published_pels_counter_rejects_fresh_preimage_wrong_successor(self):
        # This is the separate v1 PELS project, not the v2 P2PKH demo.
        from tools.verify_project_contract import check_engines, verify_bundle
        manifest = ROOT / 'projects/pels-counter/versions/v0.1.0/contract/manifest.json'
        report = verify_bundle(manifest, sha256(manifest.read_bytes()).hexdigest(), self.node)
        self.assertEqual(report['status'], 'passed')
        self.assertEqual(len(report['steps']), 2)
        for step in report['steps']:
            parent = Transaction.parse(bytes.fromhex(step['parent_tx']))
            valid = Transaction.parse(bytes.fromhex(step['raw_tx']))
            out = valid.outputs[0]
            state = int.from_bytes(out.script[1:6], 'little')
            wrong = out.script[:1] + ((state + 1) % (1 << 32)).to_bytes(5, 'little') + out.script[6:]
            bad = replace(valid, outputs=(replace(out, script=wrong),)).with_script(0, b'')
            # Bypass WASM and compute a fresh preimage for the malicious tx.
            preimage = preimage_forkid(bad, 0, parent.outputs[0].value, parent.outputs[0].script[7:], 65)
            bad = bad.with_script(0, push(preimage))
            verdicts = check_engines(bad, parent, self.node)
            self.assertFalse(verdicts['chain_gang'])
            if self.node:
                self.assertFalse(verdicts['bsv_node'])


if __name__ == '__main__':
    unittest.main()
