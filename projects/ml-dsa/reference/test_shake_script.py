"""Exercise the SHAKE Script with the independent chain-gang interpreter."""

from functools import cache
from hashlib import shake_128, shake_256
import os
from pathlib import Path
import unittest

from shake_script import keccak_f1600_script, shake128_script, shake256_script
from fourthgraph.benchmark.validation import NODE_CHRONICLE, NODE_GENESIS_FLAGS, NODE_UTXO_AFTER_CHRONICLE, Node
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.compiler.source import evaluate
from fourthgraph.wallet.ml_dsa.fips204 import PARAMETER_SETS
from fourthgraph.wallet.ml_dsa.polynomial import DEGREE
from tx_engine import Context, Script, Tx
from tx_engine.interface.verify_script import ScriptFlags


@cache
def _forth_builder():
    source = Path(__file__).resolve().parents[1] / 'forth' / 'shake-bsv.fth'
    return ScriptBuilder.from_file(source)


def _forth_shake256(message_bytes, output_bytes):
    return _forth_builder().emit('ml-dsa-shake256', b'', message_bytes, output_bytes)


def _engine_script(raw):
    script = Script()
    script.append_data(raw)
    return script


def _phase_layout(state, phase):
    # The reference uses little-endian lanes at x + 5*y. Packed phase zero
    # represents each lane as a big-endian word rotated right by 16 bits.
    shift = 2 + 4 * phase
    lanes = [state[offset:offset + 8][::-1] for offset in range(0, len(state), 8)]
    return b"".join(lane[-shift:] + lane[:-shift] for lane in lanes)


def _sentinel_lock(kernel, expected):
    return (push(b'main') + asm('OP_SWAP') + push(b'alt') + asm('OP_TOALTSTACK')
            + kernel + push(expected) + asm('OP_EQUALVERIFY')
            + push(b'main') + asm('OP_EQUALVERIFY OP_FROMALTSTACK') + push(b'alt') + asm('OP_EQUAL'))


class ShakeScriptTests(unittest.TestCase):
    def test_forth_lowering_shortens_production_shake(self):
        workloads = ((32, 221, 423), (48, 221, 423), (64, 221, 423), (98, 64, 232),
                     (832, 32, 1379), (832, 48, 1379), (1088, 64, 1764))
        for message_bytes, output_bytes, savings in workloads:
            with self.subTest(message_bytes=message_bytes, output_bytes=output_bytes):
                message = bytes((index * 129 + 7) % 256 for index in range(message_bytes))
                script = _forth_shake256(message_bytes, output_bytes)
                self.assertLessEqual(len(script), len(shake256_script(message_bytes, output_bytes)) - savings)
                code = push(message) + script + push(shake_256(message).digest(output_bytes)) + asm('OP_EQUAL')
                self.assertTrue(Context(script=_engine_script(code), tx_version=1).evaluate())

    def test_zero_state_permutation(self):
        # XKCP tests/TestVectors/KeccakF-1600-IntermediateValues.txt, final lanes.
        zero_state_lanes = '''
        F1258F7940E1DDE7 84D5CCF933C0478A D598261EA65AA9EE BD1547306F80494D 8B284E056253D057
        FF97A42D7F8E6FD4 90FEE5A0A44647C4 8C5BDA0CD6192E76 AD30A6F71B19059C 30935AB7D08FFC64
        EB5AA93F2317D635 A9A6E6260D712103 81A57C16DBCF555F 43B831CD0347C826 01F22F1A11A5569F
        05E5635A21D9AE61 64BEFEF28CC970F2 613670957BC46611 B87C5A554FD00ECB 8C3EE88A1CCF32C8
        940C7922AE3A2614 1841F924A2C509E4 16F53526E70465C2 75F644E97F30A13B EAF1FF7B5CECA249
        '''
        lanes = [bytes.fromhex(lane) for lane in zero_state_lanes.split()]
        cases = [("little-endian", keccak_f1600_script(), b"".join(lane[::-1] for lane in lanes))]
        for input_phase, output_rotation in ((0, 6), (1, 2)):
            script = _forth_builder().emit("shake-permutation", b"", input_phase)
            expected = b"".join(lane[-output_rotation:] + lane[:-output_rotation] for lane in lanes)
            cases.append((f"phase {input_phase}", script, expected))
        for layout, script, expected in cases:
            with self.subTest(layout=layout):
                # Leave a sentinel on each stack before executing the reusable fragment.
                code = push(b'main') + push(b'alt') + asm('OP_TOALTSTACK') + push(bytes(200))
                code += script + push(expected) + asm('OP_EQUALVERIFY')
                code += push(b'main') + asm('OP_EQUALVERIFY OP_FROMALTSTACK') + push(b'alt') + asm('OP_EQUAL')
                self.assertTrue(Context(script=_engine_script(code), tx_version=1).evaluate())

    def test_packed_rows_match_lane_permutation_across_lane_boundaries(self):
        edge_bits = b''.join((1 << (63 if lane % 2 else 0)).to_bytes(8, 'little') for lane in range(25))
        for state in (edge_bits, bytes(range(200))):
            with self.subTest(state=state.hex()):
                code = push(state) + asm('OP_DUP') + keccak_f1600_script() + asm('OP_SWAP')
                code += keccak_f1600_script(packed_rows=False) + asm('OP_EQUAL')
                self.assertTrue(Context(script=_engine_script(code), tx_version=1).evaluate())

    def test_padding_and_squeezing_match_hashlib(self):
        modes = ((shake128_script, shake_128, 168),
                 (shake256_script, shake_256, 136),
                 (_forth_shake256, shake_256, 136))
        for emitter, oracle, rate in modes:
            lengths = ((0, 1), (0, 32), (34, 32), (rate - 1, 64), (rate, 64), (rate + 1, 2 * rate),
                       (rate + 1, rate + 37), (2 * rate - 1, 2 * rate + 7))
            for input_bytes, output_bytes in lengths:
                with self.subTest(xof=emitter.__name__, input_bytes=input_bytes, output_bytes=output_bytes):
                    message = bytes((index * 129 + 7) % 256 for index in range(input_bytes))
                    expected = oracle(message).digest(output_bytes)
                    code = push(b'main') + push(b'alt') + asm('OP_TOALTSTACK') + push(message)
                    code += emitter(input_bytes, output_bytes) + push(expected) + asm('OP_EQUALVERIFY')
                    code += push(b'main') + asm('OP_EQUALVERIFY OP_FROMALTSTACK') + push(b'alt') + asm('OP_EQUAL')
                    self.assertTrue(Context(script=_engine_script(code), tx_version=2).evaluate())

    def test_wrong_input_length_fails(self):
        for emitter in (shake256_script, _forth_shake256):
            with self.subTest(xof=emitter.__name__):
                code = push(b'a') + emitter(2, 32) + asm('OP_DROP OP_1')
                self.assertFalse(Context(script=_engine_script(code), tx_version=1).evaluate(quiet=True))

    def test_explicit_chronicle_context(self):
        message = bytes(range(34))
        regimes = ((14999, 14998), (15000, 14999), (15001, 15000))
        for emitter, oracle in ((shake128_script, shake_128), (shake256_script, shake_256),
                                (_forth_shake256, shake_256)):
            digest = oracle(message).digest(32)
            lock = emitter(len(message), len(digest)) + push(digest) + asm('OP_EQUAL')
            # Synthetic inputs/UTXOs isolate the Script primitive from signing.
            funding = Transaction((Input(b'\x53' * 32, 0),), (Output(1000, lock),), version=1)
            parent = Tx.parse(funding.serialize())
            for version in (1, 2):
                for spend_height, utxo_height in regimes:
                    for matches in (True, False):
                        with self.subTest(xof=emitter.__name__, version=version,
                                          height=spend_height, matches=matches):
                            payload = message if matches else b'\xff' + message[1:]
                            spend = Transaction(
                                (Input(funding.txid_wire(), 0, push(payload)),),
                                (Output(900, asm('OP_1')),),
                                version=version,
                            )
                            candidate = Tx.parse(spend.serialize())
                            args = ([parent], spend_height, 15000, [(funding.txid(), 0, utxo_height)])
                            if matches:
                                candidate.validate_with_chronicle_context(*args, consensus_only=True)
                            else:
                                with self.assertRaises(ValueError):
                                    candidate.validate_with_chronicle_context(*args, consensus_only=True)


class PackedShakeScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cookie = os.environ.get('REGTEST_COOKIE')
        cls.node = Node(os.environ.get('REGTEST_URL', 'http://127.0.0.1:18443'), cookie) if cookie else None

    def _replay(self, lock, payload, *, accepted=True):
        activation = 3
        funding = Transaction((Input(b'\x53' * 32, 0),), (Output(1000, lock),))
        requests = []
        for version, creation, spend_height in ((1, 1, 2), (1, 1, 4), (1, 3, 4), (2, 1, 4), (2, 3, 4)):
            with self.subTest(version=version, creation=creation, spend_height=spend_height):
                spend = Transaction((Input(funding.txid_wire(), 0, push(payload)),),
                                    (Output(900, asm('OP_1')),), version=version)
                context = dict(spend_height=spend_height, activation_height=activation, utxo_heights=(creation,))
                if accepted:
                    validate_at_heights(spend, (funding,), **context)
                else:
                    with self.assertRaises(ValueError):
                        validate_at_heights(spend, (funding,), **context)
                if self.node:
                    flags = NODE_GENESIS_FLAGS | ScriptFlags.SCRIPT_VERIFY_MINIMALDATA
                    if spend_height >= activation:
                        flags |= NODE_CHRONICLE
                    if creation >= activation:
                        flags |= NODE_UTXO_AFTER_CHRONICLE
                    requests.append(dict(tx=spend.serialize().hex(), n=0, flags=flags, reportflags=True,
                                         txo=dict(lock=lock.hex(), value=1000, height=creation)))
        if self.node:
            results = self.node.call('verifyscript', [requests, False, 50_000])
            self.assertEqual([row['flags'] for row in results], [request['flags'] for request in requests])
            self.assertEqual([row['result'] for row in results], ['ok' if accepted else 'error'] * len(requests), results)

    def test_packed_permutation_preserves_all_lanes_and_both_phases(self):
        builder = _forth_builder()
        edge_bits = b''.join((1 << (63 if lane % 2 else 0)).to_bytes(8, 'little') for lane in range(25))
        for state in (edge_bits, bytes(range(200)), shake_256(b'packed Keccak phase fixture').digest(200)):
            oracle = Context(script=_engine_script(push(state) + keccak_f1600_script(packed_rows=False)), tx_version=1)
            self.assertTrue(oracle.evaluate_core())
            self.assertEqual(oracle.stack.size(), 1)
            permuted = oracle.stack[0]
            for phase in (0, 1):
                with self.subTest(state=state.hex(), phase=phase):
                    # Exercise a live value between the resident masks and the state.
                    live = b'live'
                    code = builder.emit('shake-packed-mask-bank', b'') + push(live) + asm('OP_SWAP')
                    code = builder.emit('shake-packed-permutation', code, phase, 1)
                    code += asm('OP_SWAP') + push(live) + asm('OP_EQUALVERIFY')
                    code = builder.emit('shake-packed-drop-masks', code)
                    self._replay(_sentinel_lock(code, _phase_layout(permuted, phase ^ 1)), _phase_layout(state, phase))

    def test_packed_sponge_matches_hashlib_at_padding_and_rate_edges(self):
        builder = _forth_builder()
        rate = 136
        lengths = ((0, 1), (0, 2 * rate + 1), *((rate - pad, 64) for pad in range(1, 10)),
                   (rate, rate - 1), (rate + 1, rate), (2 * rate, rate + 1),
                   (3 * rate + 9, 2 * rate), (4 * rate - 1, 3 * rate + 19))
        for message_bytes, output_bytes in lengths:
            with self.subTest(message_bytes=message_bytes, output_bytes=output_bytes):
                message = shake_256(b'packed SHAKE input').digest(message_bytes)
                expected = shake_256(message).digest(output_bytes)
                code = builder.emit('ml-dsa-shake256-packed', b'', message_bytes, output_bytes)
                lock = _sentinel_lock(code, expected)
                self.assertTrue(Context(script=_engine_script(push(message) + lock), tx_version=1).evaluate())

    def test_packed_sponge_validates_across_eras_with_minimal_pushes(self):
        builder = _forth_builder()
        for message_bytes, output_bytes in ((135, 1), (279, 409), (832, 32), (1088, 64)):
            with self.subTest(message_bytes=message_bytes, output_bytes=output_bytes):
                message = shake_256(b'packed SHAKE era fixture').digest(message_bytes)
                expected = shake_256(message).digest(output_bytes)
                code = builder.emit('ml-dsa-shake256-packed', b'', message_bytes, output_bytes)
                lock = _sentinel_lock(code, expected)
                self._replay(lock, message)
        self._replay(lock, message[:-1], accepted=False)

    def test_packed_sponge_reuses_a_bank_below_live_values(self):
        builder = _forth_builder()
        first = shake_256(b'resident SHAKE first message').digest(98)
        second = shake_256(b'resident SHAKE second message').digest(279)
        live = b'keep the first digest'
        code = builder.emit('shake-packed-mask-bank', b'')
        code = builder.emit('ml-dsa-shake256-packed-bank', code, len(first), 64, 0)
        code += push(live) + push(second)
        code = builder.emit('ml-dsa-shake256-packed-bank', code, len(second), 273, 2)
        code += push(shake_256(second).digest(273)) + asm('OP_EQUALVERIFY')
        code += push(live) + asm('OP_EQUALVERIFY')
        code = builder.emit('shake-packed-drop-masks', code)
        self._replay(_sentinel_lock(code, shake_256(first).digest(64)), first)

    def test_payment_hashes_use_packed_shake(self):
        source = Path(__file__).resolve().parents[1] / 'forth' / 'challenge.fth'
        builder = ScriptBuilder.from_file(source)
        scalar = builder.emit('ml-dsa-shake256-scalar', b'', 98, 64)
        self.assertEqual(builder.emit('ml-dsa-shake256', b'', 98, 64), scalar)
        self.assertEqual(builder.emit('ml-dsa-hash-mu', b'', bytes(67), 31), scalar)
        payment_mu = builder.emit('ml-dsa-shake256-packed', b'', 98, 64)
        self.assertEqual(builder.emit('ml-dsa-hash-mu', b'', bytes(66), 32), payment_mu)
        self.assertEqual(builder.emit('ml-dsa-hash-mu', b'', b'', 32), payment_mu)
        for profile in PARAMETER_SETS:
            with self.subTest(profile=profile.name):
                profile_id = int(profile.name.rsplit('-', 1)[1])
                parameters, = evaluate(builder.words['ml-dsa-bsv-profile'], profile_id)
                message_bytes = 64 + profile.rows * DEGREE * profile.high_bits // 8
                packed = builder.emit('ml-dsa-shake256-packed', b'', message_bytes, profile.challenge_bytes)
                self.assertEqual(builder.emit('ml-dsa-hash-challenge', b'', parameters), packed)
                sampling = builder.emit('ml-dsa-shake256-packed', b'', profile.challenge_bytes, 221)
                sampling = builder.emit('ml-dsa-sample-stream', sampling, DEGREE - profile.challenge_weight)
                self.assertEqual(builder.emit('ml-dsa-sample-challenge', b'', parameters), sampling)


if __name__ == '__main__':
    unittest.main()
