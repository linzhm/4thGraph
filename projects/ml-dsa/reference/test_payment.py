"""Complete ML-DSA payments across Chronicle activation contexts."""

from dataclasses import replace
from hashlib import sha256
from itertools import product
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from fips204 import (
    CHALLENGE_BYTES, GAMMA1, ML_DSA_65, ML_DSA_87, RESPONSE_BITS, RESPONSE_NORM_LIMIT, SIGNATURE_BYTES, _pack, _unpack,
)
from mldsa import test_only_vector as make_test_vector
from payment import authorization, sign_spend
from script import _VerifierVersion, _historical_forth_lock, _historical_lock, locking_script
from sdk_adapter import lock, recognize
from signature_script import HINT_ROWS, HINT_WEIGHT_LIMIT, RESPONSE_COUNT, RESPONSE_PACKED_BYTES
from polynomial import DEGREE
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.transaction import SIGHASH_TYPES, Input, Output, Transaction


TEST_SEED = bytes(range(32))
TRANSACTION_VERSIONS = (1, 2)
PAYMENT_MODES = (
    ('forkid', 'all', (0x41, 0xc1)),
    ('forkid', 'none', (0x42, 0xc2)),
    ('forkid', 'single', (0x43, 0xc3)),
    ('otda', 'all', (0x61, 0xe1)),
    ('otda', 'none', (0x62, 0xe2)),
    ('otda', 'single', (0x63, 0xe3)),
)
HEIGHT_CONTEXTS = ((2, (1, 1)), (4, (1, 1)), (4, (1, 3)), (4, (3, 1)), (4, (3, 3)))
VARIANTS = ('original', 'last_output_value', 'locktime', 'signature_byte')
# Independently listed positive variants in each output-commitment mode.
VALID_VARIANTS = {
    ('all', True): {'original'},
    ('none', True): {'original', 'last_output_value'},
    ('single', True): {'original'},
    ('single', False): {'original', 'last_output_value'},
}


class PaymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.openssl = os.environ.get('ML_DSA_OPENSSL', 'openssl')
        cls.public_key, _ = make_test_vector(TEST_SEED, bytes(32), openssl=cls.openssl)
        funding = Transaction((Input(b'\x61' * 32, 0),), (Output(10_000, locking_script(cls.public_key)),))
        other = Transaction((Input(b'\x42' * 32, 0),), (Output(1_000, b'\x51'),))
        cls.parents = other, funding
        cls.funding_raw = funding.serialize()

    def signer(self, digest):
        public_key, signature = make_test_vector(TEST_SEED, digest, openssl=self.openssl)
        self.assertEqual(public_key, self.public_key)
        return signature

    def payment(self, flag, version, paired):
        inputs = tuple(Input(parent.txid_wire(), 0) for parent in self.parents)
        outputs = (Output(500, b'\x51'), Output(10_400, b'\x51')) if paired else (Output(10_900, b'\x51'),)
        tx = Transaction(inputs, outputs, version=version)
        return sign_spend(tx, 1, self.funding_raw, self.public_key, self.signer, sighash=flag)

    def check_spend(self, spend, expected, height, creation_heights, *, parents=None):
        if parents is None:
            parents = self.parents
        arguments = {'spend_height': height, 'activation_height': 3, 'utxo_heights': creation_heights}
        if expected:
            validate_at_heights(spend, parents, **arguments)
        else:
            with self.assertRaisesRegex(ValueError, 'Error evaluating the script'):
                validate_at_heights(spend, parents, **arguments)
        if executable := os.environ.get('ML_DSA_BSVS'):
            self.check_lean(executable, spend, parents, expected, height, creation_heights)
        if cookie_path := os.environ.get('REGTEST_COOKIE'):
            self.check_node(cookie_path, spend, parents, expected, height, creation_heights)

    def test_larger_parameter_sets_bind_actual_spends(self):
        for parameters in (ML_DSA_65, ML_DSA_87):
            def vector(message):
                return make_test_vector(TEST_SEED, message, openssl=self.openssl, parameters=parameters)

            key, placeholder = vector(bytes(32))
            profile = f'pure-{parameters.name.lower()}'
            script = lock(key, profile)
            self.assertEqual(recognize(script, key), {'template': profile})
            with self.assertRaisesRegex(ValueError, 'does not match'):
                lock(key, 'pure-ml-dsa-44')
            other = self.parents[0]
            funding = Transaction((Input(b'\x61' * 32, 0),), (Output(10_000, script),))
            parents = (other, funding)
            inputs = tuple(Input(parent.txid_wire(), 0) for parent in parents)
            for flag, version, height, creation in ((0x41, 1, 2, 1), (0x61, 2, 4, 3), (0x63, 2, 4, 3)):
                with self.subTest(parameters=parameters.name, sighash=flag):
                    # Input 1 has no same-index output in the SINGLE case.
                    tx = Transaction(inputs, (Output(10_900, b'\x51'),), version=version)
                    spend = sign_spend(tx, 1, funding.serialize(), key, lambda digest: vector(digest)[1], sighash=flag)
                    auth = authorization(spend, 1, funding.outputs[0].value, flag)
                    self.assertEqual(auth.companion, flag == 0x63)
                    self.check_spend(spend, True, height, (creation,) * 2, parents=parents)
                    self.check_spend(spend.with_script(1, auth.witness(placeholder)), False, height,
                                     (creation,) * 2, parents=parents)
                    self.check_spend(spend.with_script(1, auth.witness(self.signer(auth.checked_digest()))), False,
                                     height, (creation,) * 2, parents=parents)
                    if flag != 0x63:
                        changed = replace(spend, outputs=(Output(10_899, b'\x51'),))
                        self.check_spend(changed, False, height, (creation,) * 2, parents=parents)

    def test_larger_parameter_sets_spend_original_locks(self):
        for parameters, expected_hash in (
                (ML_DSA_65, "a8eb2b60170dd09d04f429978d17b6d49ff9e16280bc182b3a8345971cdc7ac0"),
                (ML_DSA_87, "267b6a09ac48cc79919f79dec6a450e3cd0b3f61649a747941f71d5d995bef4e")):
            def vector(message):
                return make_test_vector(TEST_SEED, message, openssl=self.openssl, parameters=parameters)

            with self.subTest(parameters=parameters.name):
                key, _ = vector(bytes(32))
                previous = locking_script(key, legacy=True)
                self.assertEqual(sha256(previous).hexdigest(), expected_hash)
                self.assertEqual(recognize(previous, key), {'template': f'pure-{parameters.name.lower()}'})
                funding = Transaction((Input(b'\x61' * 32, 0),), (Output(10_000, previous),))
                tx = Transaction((Input(funding.txid_wire(), 0),), (Output(9_900, locking_script(key)),))
                spend = sign_spend(tx, 0, funding.serialize(), key, lambda digest: vector(digest)[1])
                self.check_spend(spend, True, 2, (1,), parents=(funding,))

    def check_lean(self, executable, spend, parents, expected, height, creation_heights):
        prevouts = []
        for txin, parent, creation in zip(spend.inputs, parents, creation_heights, strict=True):
            prevout = parent.outputs[txin.vout]
            prevouts.append(dict(txid=parent.txid_wire()[::-1].hex(), vout=txin.vout, height=creation,
                                 satoshis=prevout.value, script=prevout.script.hex()))
        with TemporaryDirectory(prefix='ml-dsa-lean-') as directory:
            tx_file = Path(directory, 'tx.hex')
            prevouts_file = Path(directory, 'prevouts.json')
            tx_file.write_text(spend.serialize().hex())
            prevouts_file.write_text(json.dumps(prevouts))
            result = subprocess.run([
                executable, 'eval', '--tx', f'@{tx_file}', '--prevouts', f'@{prevouts_file}',
                '--consensus', 'true', '--spend-height', str(height), '--config', 'sv-regtest',
                '--genesis-height', '1', '--chronicle-height', '3',
            ], check=True, capture_output=True, text=True, timeout=60)
        verdict = json.loads(result.stdout)
        self.assertEqual(verdict['verdict'], 'valid' if expected else 'invalid', verdict)

    def check_node(self, cookie_path, spend, parents, expected, height, creation_heights):
        from base64 import b64encode
        from urllib.request import Request, urlopen

        index = len(parents) - 1
        prevout = parents[index].outputs[spend.inputs[index].vout]
        creation = creation_heights[index]
        flags = sum(1 << bit for bit in (1, 2, 3, 16, 18, 19))
        flags |= (1 << 20) if height >= 3 else 0
        flags |= (1 << 21) if creation >= 3 else 0
        request = dict(tx=spend.serialize().hex(), n=index, flags=flags, reportflags=True,
                       txo=dict(lock=prevout.script.hex(), value=prevout.value, height=creation))
        data = json.dumps(dict(jsonrpc='1.0', id='ml-dsa', method='verifyscript',
                               params=[[request], False, 5000])).encode()
        cookie = b64encode(Path(cookie_path).read_bytes().strip()).decode()
        headers = {'Authorization': 'Basic ' + cookie, 'Content-Type': 'application/json'}
        url = os.environ.get('REGTEST_URL', 'http://127.0.0.1:18443')
        with urlopen(Request(url, data, headers), timeout=30) as response:
            reply = json.load(response)
        self.assertIsNone(reply['error'])
        result = reply['result'][0]
        self.assertEqual(result['flags'], flags)
        self.assertEqual(result['result'], 'ok' if expected else 'error', result)

    def test_sighash_activation_and_output_eras(self):
        self.assertEqual({flag for _, _, flags in PAYMENT_MODES for flag in flags}, SIGHASH_TYPES)
        modes = tuple((family, outputs, flag, paired)
                      for family, outputs, flags in PAYMENT_MODES for flag in flags
                      for paired in ((True, False) if outputs == 'single' else (True,)))
        shapes = tuple((flag, paired) for _, _, flag, paired in modes)
        domain = set(product(TRANSACTION_VERSIONS, shapes, HEIGHT_CONTEXTS, VARIANTS))
        self.assertEqual(len(shapes), 16)
        self.assertEqual(len(set(shapes)), 16)
        self.assertEqual(len(domain), 640)
        visited = set()
        matched = {True: 0, False: 0}
        for version, (family, outputs, flag, paired) in product(TRANSACTION_VERSIONS, modes):
            spend = self.payment(flag, version, paired)
            auth = authorization(spend, 1, 10_000, flag)
            self.assertEqual(auth.companion, family == 'otda' and not paired)
            witness = spend.inputs[1].script
            # The one-byte selector follows the signature push. Flip one challenge bit.
            signature = witness[-SIGNATURE_BYTES - 1:-1]
            self.assertEqual(witness, auth.witness(signature))
            changed_signature = bytes((signature[0] ^ 1,)) + signature[1:]
            last = replace(spend.outputs[-1], value=spend.outputs[-1].value - 1)
            variants = {
                'original': spend,
                'last_output_value': replace(spend, outputs=(*spend.outputs[:-1], last)),
                'locktime': replace(spend, locktime=1),
                'signature_byte': spend.with_script(1, auth.witness(changed_signature)),
            }
            self.assertEqual(set(variants), set(VARIANTS))
            for (height, creation), (variant, transaction) in product(HEIGHT_CONTEXTS, variants.items()):
                with self.subTest(version=version, sighash=hex(flag), paired=paired, height=height,
                                  creation=creation, variant=variant):
                    case = (version, (flag, paired), (height, creation), variant)
                    self.assertIn(case, domain)
                    self.assertNotIn(case, visited)
                    visited.add(case)
                    expected = (family == 'forkid' or height >= 3) and variant in VALID_VARIANTS[outputs, paired]
                    self.check_spend(transaction, expected, height, creation)
                    matched[expected] += 1

        self.assertEqual(visited, domain)
        self.assertEqual(matched, {True: 216, False: 424})

    def test_invalid_signer_response(self):
        signed = self.payment(0x41, 2, True)
        unsigned = signed.with_script(1, b'')
        with self.assertRaisesRegex(ValueError, 'invalid ML-DSA-44 signature'):
            sign_spend(unsigned, 1, self.funding_raw, self.public_key, lambda digest: b'')

    def test_signature_boundaries_in_complete_payments(self):
        response_end = CHALLENGE_BYTES + RESPONSE_PACKED_BYTES
        for flag, version, height, creation in ((0x41, 1, 2, (1, 1)), (0x61, 2, 4, (1, 3))):
            spend = self.payment(flag, version, True)
            auth = authorization(spend, 1, 10_000, flag)
            signature = spend.inputs[1].script[-SIGNATURE_BYTES - 1:-1]
            self.assertEqual(spend.inputs[1].script, auth.witness(signature))
            values = _unpack(signature[CHALLENGE_BYTES:response_end], RESPONSE_COUNT * DEGREE, RESPONSE_BITS)
            invalid = {
                'short signature': signature[:-1],
                'long signature': signature + b'\x00',
                'hint weight over limit': signature[:-1] + bytes((HINT_WEIGHT_LIMIT + 1,)),
                'nonzero hint padding': signature[:response_end] + bytes(HINT_WEIGHT_LIMIT - 1)
                + b'\x80' + bytes(HINT_ROWS),
            }
            for position, value in product((0, len(values) - 1),
                                           (GAMMA1 - RESPONSE_NORM_LIMIT, GAMMA1 + RESPONSE_NORM_LIMIT)):
                changed = values.copy()
                changed[position] = value
                invalid[f'response norm at {position}, value {value}'] = (
                    signature[:CHALLENGE_BYTES] + _pack(changed, RESPONSE_BITS) + signature[response_end:]
                )
            with self.subTest(sighash=hex(flag), case='valid control'):
                self.check_spend(spend, True, height, creation)
            for case, malformed in invalid.items():
                with self.subTest(sighash=hex(flag), case=case):
                    candidate = spend.with_script(1, auth.witness(malformed))
                    self.check_spend(candidate, False, height, creation)

    def test_historical_locks_remain_recognizable_and_spendable(self):
        earlier = (
            (_historical_lock(self.public_key, compact=False),
             '3905094cfb41cad09a939cfe8c8264400faf264a6db0cb30851c7dbdefd93295'),
            (_historical_lock(self.public_key, compact=True),
             '899fc5fd435d593e37fe00af3c834d814d57af4abcd63bf632d0e7870c7fc77f'),
            (_historical_forth_lock(self.public_key, version=_VerifierVersion.V02),
             'f579d4c51555f5e5b7820250af52c091112827b8ae9daa2c6500b37fa3832a2e'),
            (_historical_forth_lock(self.public_key, version=_VerifierVersion.V03),
             '1be9cf198ad5fdb4ac6355ad6826b1eaca4390180f2d5b4d76510db34b2a4a8c'),
            (_historical_forth_lock(self.public_key, version=_VerifierVersion.V04),
             '5ce650cd40ac69c56016541b107328ff45e03d1bfbd9053ae499ecf5d9721799'),
            (_historical_forth_lock(self.public_key, version=_VerifierVersion.V05),
             '4d88ce30f46434e769bbd4ace945758079e881800f999c1b56e263706789bbce'),
            (_historical_forth_lock(self.public_key, version=_VerifierVersion.V06),
             '9a27ff151a0f078aa50d15597067a07aade2a61265b3b34cad86362b3b62beac'),
            (_historical_forth_lock(self.public_key, version=_VerifierVersion.V07),
             '45bb991c7cb90c80e8ce91ba2d58f8569a89dadd068107e14a058b55c1c43547'),
            (_historical_forth_lock(self.public_key, version=_VerifierVersion.V08),
             '7be7166abb197839427b20ba9115a63f4432cc581caff5d527d638abea6ada58'),
            (_historical_forth_lock(self.public_key, version=_VerifierVersion.V09),
             'b31c775465ff2767848e7ced89784f64d36d3146f4c66e3952c06d72bf491f59'),
            (_historical_forth_lock(self.public_key, version=_VerifierVersion.V10),
             '2588e18265ec05730b7b72db4eb73c426fde9112719fccb161ffa765ed465af9'),
        )
        for previous_lock, fingerprint in earlier:
            self.assertEqual(sha256(previous_lock).hexdigest(), fingerprint)
            self.assertLess(len(locking_script(self.public_key)), len(previous_lock))
            self.assertEqual(recognize(previous_lock, self.public_key), {'template': 'pure-ml-dsa-44'})
            funding = replace(self.parents[1], outputs=(Output(10_000, previous_lock),))
            parents = self.parents[0], funding
            inputs = tuple(Input(parent.txid_wire(), 0) for parent in parents)
            tx = Transaction(inputs, (Output(10_900, b'\x51'),), version=2)
            for flag in (0x41, 0x61, 0x63):
                with self.subTest(previous_lock_bytes=len(previous_lock), sighash=hex(flag)):
                    spend = sign_spend(tx, 1, funding.serialize(), self.public_key, self.signer, sighash=flag)
                    validate_at_heights(spend, parents, spend_height=4, activation_height=3, utxo_heights=(1, 3))
                    if cookie_path := os.environ.get('REGTEST_COOKIE'):
                        self.check_node(cookie_path, spend, parents, True, 4, (1, 3))

    def test_unrecognized_lock_is_rejected_before_signing(self):
        funding = replace(self.parents[1], outputs=(Output(10_000, b'\x51'),))
        unsigned = Transaction((Input(funding.txid_wire(), 0),), (Output(9_900, b'\x51'),))

        def unexpected_signer(_):
            self.fail('an unrecognized funding output reached the external signer')

        with self.assertRaisesRegex(ValueError, 'canonical template'):
            sign_spend(unsigned, 0, funding.serialize(), self.public_key, unexpected_signer)


if __name__ == '__main__':
    unittest.main()
