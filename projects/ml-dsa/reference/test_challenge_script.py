"""Check the bounded ML-DSA challenge sampler against the FIPS reference."""

from pathlib import Path
import unittest

from challenge_script import sample_from_stream_script, sample_in_ball_script
from fourthgraph.wallet.ml_dsa.fips204 import CHALLENGE_SIGN_BYTES, CHALLENGE_WEIGHT, PARAMETER_SETS, SAMPLE_IN_BALL_BYTES, sample_challenge
from fourthgraph.wallet.ml_dsa.polynomial import DEGREE, MODULUS
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.api import BuildRequest, build
from tx_engine import Context, Script


def pack(polynomial, *, signed=False):
    if signed:
        return bytes(abs(value) | (0x80 if value < 0 else 0) for value in polynomial)
    return b''.join((value % MODULUS).to_bytes(3, 'little') for value in polynomial)


class ChallengeScriptTests(unittest.TestCase):
    def check(self, script, value, expected, *, version=2, creation=3, height=4):
        if expected is None:
            lock = script + asm('OP_DROP OP_1')
        else:
            lock = script + push(expected) + asm('OP_EQUAL')
        parent = Transaction((Input(b'\xfa' * 32, 0),), (Output(1_000, lock),))
        spend = Transaction((Input(parent.txid_wire(), 0, push(value)),), (Output(900, b'\x51'),), version=version)
        args = dict(spend_height=height, activation_height=3, utxo_heights=(creation,))
        if expected is None:
            with self.assertRaises((RuntimeError, ValueError)):
                validate_at_heights(spend, (parent,), **args)
        else:
            validate_at_heights(spend, (parent,), **args)

    def test_standalone_forth_build_preserves_sampler_bytes(self):
        source = Path(__file__).resolve().parents[1] / "forth" / "sample-in-ball.fth"
        previous = (
            (4040, "365002a07f01c3ca9c114d51645e1238097d4247a8b2d38245907b74436f873b"),
            (5070, "41e36a3fb76454caddd6e5abd2c17ed4526e7a2806f245f5424e549110c7a088"),
            (6203, "b28c72daeb30c9e43e3fd55c233980981ad9ee1402a6032503992fa767c0d248"),
        )
        for profile, (size, digest) in zip(PARAMETER_SETS, previous, strict=True):
            with self.subTest(profile=profile.name):
                entry = f"ml-dsa-sample-stream-{profile.name.rsplit('-', 1)[1]}"
                artifact = build(BuildRequest(source, entry=entry, kind="script-builder"))["artifact"]
                self.assertEqual((artifact["script_bytes"], artifact["script_sha256"]), (size, digest))
                self.assertEqual(bytes.fromhex(artifact["script_hex"]), sample_from_stream_script(
                    signed=True, search=True, find_by_borrow=True, parameters=profile,
                ))

    def test_challenge_matches_fips_204_across_chronicle(self):
        script = sample_in_ball_script(signed=True, search=True, vector_bytes=True,
                                       direct_absorb=True, find_by_borrow=True)
        for challenge in (bytes(32), bytes(range(32)), b'\xff' * 32):
            expected = pack(sample_challenge(challenge), signed=True)
            for version in (1, 2):
                for creation, height in ((1, 2), (1, 4), (3, 4)):
                    with self.subTest(version=version, creation=creation, height=height, challenge=challenge.hex()):
                        self.check(script, challenge, expected, version=version, creation=creation, height=height)

    def test_appendix_c_limit_can_consume_the_last_byte(self):
        self.assertEqual(SAMPLE_IN_BALL_BYTES, 221)
        stream = b'\xff' * (SAMPLE_IN_BALL_BYTES - CHALLENGE_WEIGHT) + bytes(range(CHALLENGE_WEIGHT))
        for signed, search, find_by_borrow in ((False, False, False), (True, False, False),
                                               (True, True, False), (True, True, True)):
            script = sample_from_stream_script(signed=signed, search=search, find_by_borrow=find_by_borrow)
            expected = pack([-1] * CHALLENGE_WEIGHT + [0] * (256 - CHALLENGE_WEIGHT), signed=signed)
            with self.subTest(signed=signed, search=search, find_by_borrow=find_by_borrow):
                self.check(script, stream, expected)
                self.check(script, b'\xff' + stream[:-1], None)
                self.check(script, b'\xff' * SAMPLE_IN_BALL_BYTES, None)
                self.check(script, stream[:-1], None)

    def test_search_skips_one_above_each_selection_index(self):
        for parameters in PARAMETER_SETS:
            with self.subTest(parameters=parameters.name):
                first = DEGREE - parameters.challenge_weight
                draws = b''.join(bytes((i + 1, i)) for i in range(first, DEGREE - 1)) + b'\xff'
                stream = (b'\x55' * CHALLENGE_SIGN_BYTES + draws).ljust(SAMPLE_IN_BALL_BYTES, b'\x00')
                coefficients = [0] * first + [(-1 if i % 2 == 0 else 1) for i in range(parameters.challenge_weight)]
                code = push(stream) + sample_from_stream_script(
                    signed=True, search=True, find_by_borrow=True, parameters=parameters,
                )
                code += push(pack(coefficients, signed=True)) + asm('OP_EQUAL')
                script = Script()
                script.append_data(code)
                self.assertTrue(Context(script=script, tx_version=1).evaluate())


if __name__ == '__main__':
    unittest.main()
