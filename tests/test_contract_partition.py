"""Real-input Script checks for the bounded partition experiment."""
from dataclasses import replace
import os
from types import SimpleNamespace
import unittest

from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata
from fourthgraph.benchmark.cases import native_coin
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256, preimage_forkid
from fourthgraph.compiler.contract_frontend import parse_contract
from fourthgraph.replay.workflow import Replay, TestKeys
from fourthgraph.workflow.protocol import FLAG, UTXO
from fourthgraph.workflow.contract_partition import compile_partition

SOURCE = '''
DECIMAL
: ADD-ONE ( n -- n ) 1+ DUP 4294967296 = IF DROP 0 THEN ;
: SCALE ( n -- n ) DUP + DUP 4294967296 U< 0= IF 4294967296 - THEN ;
: ACCEPT ( n -- n flag ) 0 0= ;
: RUN ( n -- n flag ) ADD-ONE SCALE ACCEPT ;
: CONTRACT ( -- contract )
  ['] RUN 4G-CONTRACT
  S" current" 4G-U32 S" counter-state" 4G-PUBLIC 4G-CONSUME
  S" next" 4G-U32 S" counter-state" 4G-PUBLIC 4G-PRODUCE
  4G-ACCEPT-FLAG S" holder" 4G-AUTHORIZE 4G-ALLOW-SPLIT ;
'''


def engine_available():
    try:
        return chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


class ContractPartitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = TestKeys()
        cls.contract = parse_contract(SOURCE, entry='CONTRACT')

    def compile(self):
        return compile_partition(self.contract, owner_key=self.keys.public['alice'])

    def parent(self, lock, value, amount=10000):
        return Transaction((Input(bytes(32), 0),), (Output(amount, lock.script(0, value)),), version=2)

    def spend(self, lock, parent, phase, value, next_phase, next_value, *, signer='alice', amount=None):
        amount = parent.outputs[0].value - lock.fee_sats if amount is None else amount
        tx = Transaction((Input(parent.txid_wire(), 0),),
                         (Output(amount, lock.script(next_phase, next_value)),), version=2)
        return lock.seal(parent, tx, lambda req: self.keys.sign(replace(req, authorizer=signer)),
                         phase=phase, value=value)

    def mixed_preimage(self, lock, old_parent, new_parent, tx, sign):
        # The holder signs the new transaction; only the PELS preimage is stale.
        request = lock.signing_request(new_parent, tx, phase=0, value=19)
        signature = sign(request)
        old_tx = replace(tx, inputs=(replace(tx.inputs[0], txid=old_parent.txid_wire()),))
        old = preimage_forkid(old_tx, 0, old_parent.outputs[0].value, lock.code, FLAG)
        return tx.with_script(0, push(signature + bytes([FLAG])) + push(old[-8:]) + push(old[:-40]))

    def validate(self, tx, parent):
        validate_at_heights(tx, (parent,), spend_height=4, activation_height=2, utxo_heights=(3,))

    def reject(self, tx, parent):
        try:
            self.validate(tx, parent)
        except ValueError as error:
            if not is_chain_gang_script_rejection(error):
                raise
        else:
            self.fail('chain-gang accepted the invalid spend')

    def test_explicit_split_and_profile_are_checked(self):
        self.assertEqual(set(self.compile()), {'fused', 'serial'})
        atomic = parse_contract(SOURCE.replace('4G-ALLOW-SPLIT', ''), entry='CONTRACT')
        self.assertEqual(set(compile_partition(atomic, owner_key=self.keys.public['alice'])), {'fused'})
        altered = parse_contract(SOURCE.replace('4294967296 =', '4294967295 ='), entry='CONTRACT')
        with self.assertRaisesRegex(ValueError, 'u32 wrapping'):
            compile_partition(altered, owner_key=self.keys.public['alice'])

    @unittest.skipUnless(engine_available(), 'requires pinned chain-gang')
    def test_fused_and_serial_same_state_with_wrapping(self):
        for initial in (0, 19, (1 << 31) - 1, (1 << 32) - 1):
            with self.subTest(initial=initial):
                modes = self.compile()
                first_value = (initial + 1) % (1 << 32)
                result = (2 * first_value) % (1 << 32)
                fused = modes['fused']
                fparent = self.parent(fused, initial)
                ftx = self.spend(fused, fparent, 0, initial, 0, result)
                self.validate(ftx, fparent)
                serial = modes['serial']
                p0 = self.parent(serial, initial)
                p1 = self.spend(serial, p0, 0, initial, 1, first_value)
                self.validate(p1, p0)
                p2 = self.spend(serial, p1, 1, first_value, 2, result)
                self.validate(p2, p1)
                p3 = self.spend(serial, p2, 2, result, 0, result)
                self.validate(p3, p2)
                self.assertEqual(p3.outputs[0].script, serial.script(0, result))
                self.assertEqual(ftx.outputs[0].value - p3.outputs[0].value, 2 * serial.fee_sats)

    @unittest.skipUnless(engine_available(), 'requires pinned chain-gang')
    def test_wrong_phase_state_holder_amount_and_budget(self):
        modes = self.compile()
        for name, lock in modes.items():
            parent = self.parent(lock, 19)
            target_phase = 1 if name == 'serial' else 0
            target_value = 20 if name == 'serial' else 40
            for phase, state, signer, amount in (
                (target_phase, target_value + 1, 'alice', None),
                (0 if name == 'serial' else 1, target_value, 'alice', None),
                (target_phase, target_value, 'bob', None),
                (target_phase, target_value, 'alice', 8999),
            ):
                if name == 'fused' and phase != 0:
                    continue
                with self.subTest(mode=name, phase=phase, state=state, signer=signer, amount=amount):
                    self.reject(self.spend(lock, parent, 0, 19, phase, state, signer=signer, amount=amount), parent)
            poor = self.parent(lock, 19, 3000)
            self.reject(self.spend(lock, poor, 0, 19, target_phase, target_value), poor)
            just_enough = self.parent(lock, 19, 3001)
            self.validate(self.spend(lock, just_enough, 0, 19, target_phase, target_value), just_enough)

            # An unrelated deployed lock must not be accepted as a successor.
            other = modes['fused' if name == 'serial' else 'serial']
            tx = Transaction((Input(parent.txid_wire(), 0),),
                             (Output(9000, other.script(0, target_value)),), version=2)
            signed = lock.seal(parent, tx, lambda req: self.keys.sign(replace(req, authorizer="alice")), phase=0, value=19)
            self.reject(signed, parent)

            # The host must not sign using a different parent or state.
            with self.assertRaisesRegex(ValueError, 'actual parent'):
                lock.seal(just_enough, tx, self.keys.sign, phase=0, value=19)
            with self.assertRaisesRegex(ValueError, 'parent lock differs'):
                lock.seal(parent, tx, self.keys.sign, phase=0, value=18)


    @unittest.skipUnless(engine_available(), 'requires pinned chain-gang')
    def test_correct_signature_cannot_authenticate_old_pels_preimage(self):
        for name, lock in self.compile().items():
            with self.subTest(mode=name):
                old = self.parent(lock, 19)
                new = replace(old, inputs=(Input(bytes([1]) * 32, 0),))
                self.assertNotEqual(old.txid_wire(), new.txid_wire())
                self.assertEqual(old.outputs, new.outputs)
                phase, value = (1, 20) if name == 'serial' else (0, 40)
                tx = Transaction((Input(new.txid_wire(), 0),),
                    (Output(9000, lock.script(phase, value)),), version=2)
                sign = lambda req: self.keys.sign(replace(req, authorizer='alice'))
                self.validate(lock.seal(new, tx, sign, phase=0, value=19), new)
                self.reject(self.mixed_preimage(lock, old, new, tx, sign), new)

    @unittest.skipUnless(engine_available(), 'requires pinned chain-gang')
    def test_two_inputs_rejected_by_script_even_with_correct_signature(self):
        for name, lock in self.compile().items():
            with self.subTest(mode=name):
                parent = self.parent(lock, 19, 5000)
                other = Transaction((Input(bytes([1]) * 32, 0),), (Output(1000, asm('OP_1')),), version=2)
                phase, value = (1, 20) if name == 'serial' else (0, 40)
                single = Transaction((Input(parent.txid_wire(), 0),),
                    (Output(4000, lock.script(phase, value)),), version=2)
                self.validate(lock.seal(parent, single,
                    lambda req: self.keys.sign(replace(req, authorizer='alice')), phase=0, value=19), parent)
                tx = replace(single, inputs=(single.inputs[0], Input(other.txid_wire(), 0)))
                preimage = preimage_forkid(tx, 0, 5000, lock.code, FLAG)
                request = lock.signing_request(parent, single, phase=0, value=19)
                signature = self.keys.sign(replace(request, digest=hash256(preimage), transaction=tx, authorizer='alice'))
                tx = tx.with_script(0, push(signature + bytes([FLAG])) + push(preimage[-8:]) + push(preimage[:-40]))
                with self.assertRaises(ValueError) as error:
                    validate_at_heights(tx, (parent, other), spend_height=4, activation_height=2, utxo_heights=(3, 3))
                self.assertTrue(is_chain_gang_script_rejection(error.exception))

    @unittest.skipUnless(os.environ.get('SCRIPT_LAB_REGTEST_PROFILE'), 'requires isolated BSV regtest')
    def test_independent_deployments_on_bsv_node(self):
        node = Node(os.environ['REGTEST_URL'], os.environ['REGTEST_COOKIE'])
        self.assertEqual(node.call('getblockcount', []), 0)
        runner = Replay(node, 0, 'chronicle-v2', int(os.environ['SCRIPT_LAB_CHRONICLE_HEIGHT']))
        locks = compile_partition(self.contract, owner_key=runner.keys.public['alice'], fee_sats=10000)
        coin = native_coin('forth/contract-partition/funding', 1_030_000, p2pk=True)
        bootstrap = runner.fund(4, coin=coin)
        for slot, mode in enumerate(('fused', 'serial')):
            lock = locks[mode]
            deployment = SimpleNamespace(version=2, root=Output(1_020_000, lock.script(0, 19)))
            parent, deployed = runner.deploy(deployment, bootstrap, slot, coin=coin)
            self.assertTrue(deployed['bsv_node']['mined'])
            foreign, foreign_deployed = runner.deploy(deployment, bootstrap, slot + 2, coin=coin)
            self.assertTrue(foreign_deployed['bsv_node']['mined'])
            targets = ((0, 40),) if mode == 'fused' else ((1, 20), (2, 40), (0, 40))
            phase, value = 0, 19
            for next_phase, next_value in targets:
                def draft(state):
                    return Transaction((Input(parent.txid_wire(), 0),),
                        (Output(parent.outputs[0].value - lock.fee_sats,
                                lock.script(next_phase, state)),), version=2)
                def seal(tx, who):
                    return lock.seal(parent, tx,
                        lambda req: runner.keys.sign(replace(req, authorizer=who)),
                        phase=phase, value=value)
                wrong_state = runner.record(seal(draft(next_value + 1), 'alice'),
                                            (UTXO(parent, 0),), expected=False)
                wrong_signer = runner.record(seal(draft(next_value), 'bob'),
                                             (UTXO(parent, 0),), expected=False)
                self.assertFalse(wrong_state['bsv_node']['mined'])
                self.assertFalse(wrong_signer['bsv_node']['mined'])
                tx = seal(draft(next_value), 'alice')
                if phase == 0:
                    # Validate a complete witness for the second actual UTXO,
                    # then retain its valid signature but use the old preimage.
                    one = draft(next_value)
                    foreign_draft = replace(one, inputs=(replace(one.inputs[0], txid=foreign.txid_wire()),))
                    sign = lambda req: runner.keys.sign(replace(req, authorizer='alice'))
                    foreign_valid = lock.seal(foreign, foreign_draft, sign, phase=0, value=19)
                    height = node.call('getblockcount', []) + 1
                    context = dict(spend_height=height, activation_height=runner.activation_height,
                                   utxo_heights=(runner.traces[foreign.txid()]['height'],))
                    self.assertEqual(node.verdicts(foreign_valid, (foreign,), timeout_us=50_000, **context), [True])
                    validate_at_heights(foreign_valid, (foreign,), **context)
                    mixed = self.mixed_preimage(lock, parent, foreign, foreign_draft, sign)
                    mixed_result = runner.record(mixed, (UTXO(foreign, 0),), expected=False)
                    self.assertFalse(mixed_result['bsv_node']['mined'])
                    replayed = replace(tx, inputs=(replace(tx.inputs[0], txid=foreign.txid_wire()),))
                    control = runner.record(replayed, (UTXO(foreign, 0),), expected=False)
                    self.assertFalse(control['bsv_node']['mined'])
                accepted = runner.record(tx, (UTXO(parent, 0),))
                self.assertTrue(accepted['bsv_node']['mined'])
                parent, phase, value = tx, next_phase, next_value
            self.assertEqual(value, 40)


if __name__ == '__main__':
    unittest.main()
