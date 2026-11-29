"""Exercise the restricted counter lowering against actual parent transactions."""

from dataclasses import replace
from pathlib import Path
import re
import unittest

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_forkid
from fourthgraph.compiler.contract_frontend import parse_contract
from fourthgraph.replay.workflow import TestKeys
from fourthgraph.workflow.contract_counter import compile_counter
from fourthgraph.workflow.protocol import FLAG


def documented_source():
    path = Path(__file__).resolve().parents[1] / 'docs/language/contract-language.md'
    snippets = re.findall(r'```forth\n(.*?)```', path.read_text(), re.DOTALL)
    if len(snippets) < 2:
        raise ValueError('documented business word and contract definition are required')
    return '\n'.join(snippets[:2])


def engine_available():
    try:
        return chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


class CounterContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = TestKeys()
        cls.source = documented_source()
        cls.contract = parse_contract(cls.source, entry='counter')

    def build(self, state):
        return compile_counter(self.contract, state=state, owner_key=self.keys.public['alice'])

    def parent(self, lock):
        return Transaction((Input(bytes(32), 0),), (Output(10000, lock.script),), version=2)

    def draft(self, lock, parent, next_state, *, value=9000):
        return Transaction((Input(parent.txid_wire(), 0),), (Output(value, lock.successor(next_state)),), version=2)

    def signed(self, lock, parent, tx, who='alice'):
        return lock.seal(parent, tx, lambda request: self.keys.sign(replace(request, authorizer=who)))

    def validate(self, tx, parent):
        validate_at_heights(tx, (parent,), spend_height=4, activation_height=2, utxo_heights=(3,))

    def assert_script_rejected(self, tx, parent):
        try:
            self.validate(tx, parent)
        except ValueError as error:
            if not is_chain_gang_script_rejection(error):
                raise
        else:
            self.fail('chain-gang accepted the invalid spend')

    def test_refuses_different_rule_and_metadata(self):
        changed = parse_contract(self.source.replace('100 U<', '99 U<'), entry='counter')
        with self.assertRaisesRegex(ValueError, 'ADVANCE'):
            compile_counter(changed, state=0, owner_key=self.keys.public['alice'])
        with self.assertRaisesRegex(ValueError, 'holder'):
            compile_counter(replace(self.contract, authorizers=('alice',)), state=0,
                            owner_key=self.keys.public['alice'])
        for bad in (-1, 1 << 32, True):
            with self.subTest(state=bad), self.assertRaisesRegex(ValueError, 'u32'):
                compile_counter(self.contract, state=bad, owner_key=self.keys.public['alice'])

    @unittest.skipUnless(engine_available(), 'requires pinned chain-gang')
    def test_real_spends_accept_only_contract_successors(self):
        for state, expected in ((0, 1), (99, 100)):
            with self.subTest(state=state):
                lock = self.build(state)
                parent = self.parent(lock)
                self.validate(self.signed(lock, parent, self.draft(lock, parent, expected)), parent)
                for changed, signer in ((self.draft(lock, parent, state), 'alice'),
                                        (self.draft(lock, parent, expected, value=8999), 'alice'),
                                        (self.draft(lock, parent, expected), 'bob')):
                    self.assert_script_rejected(self.signed(lock, parent, changed, signer), parent)
        for state in (100, (1 << 32) - 1):
            with self.subTest(state=state):
                lock = self.build(state)
                parent = self.parent(lock)
                tx = self.draft(lock, parent, (state + 1) % (1 << 32))
                self.assert_script_rejected(self.signed(lock, parent, tx), parent)

    @unittest.skipUnless(engine_available(), 'requires pinned chain-gang')
    def test_wrong_actual_parent_and_replayed_witness_fail(self):
        lock = self.build(10)
        parent = self.parent(lock)
        tx = self.draft(lock, parent, 11)
        signed = self.signed(lock, parent, tx)
        foreign = replace(parent, locktime=1)
        wrong_tx = replace(tx, inputs=(replace(tx.inputs[0], txid=foreign.txid_wire()),))
        with self.assertRaisesRegex(ValueError, 'actual parent'):
            lock.signing_request(parent, wrong_tx)
        self.assert_script_rejected(wrong_tx.with_script(0, signed.inputs[0].script), foreign)

        # The holder signs the new spend correctly while the PELS witness still
        # claims the old preimage. This isolates transaction binding from owner
        # signature verification.
        fresh = self.signed(lock, foreign, wrong_tx)
        self.validate(fresh, foreign)
        request = lock.signing_request(foreign, wrong_tx)
        signature = self.keys.sign(replace(request, authorizer='alice'))
        old_preimage = preimage_forkid(tx, 0, parent.outputs[0].value, lock.code, FLAG)
        stale = push(signature + bytes([FLAG])) + push(old_preimage[-8:]) + push(old_preimage[:-40])
        self.assert_script_rejected(wrong_tx.with_script(0, stale), foreign)

if __name__ == '__main__':
    unittest.main()
