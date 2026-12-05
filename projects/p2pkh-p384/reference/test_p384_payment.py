"""Complete-input payment fixtures. All scalars in this file are public test data."""

from dataclasses import replace
from hashlib import new, sha256
from itertools import product
import json
import os
from pathlib import Path
import unittest

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

from fourthgraph.benchmark.validation import Node, chain_verdict
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, SIGHASH_TYPES, Transaction
from p384_payment import (
    COMPANION_CODE, CURRENT_TEMPLATE, CURVE, HASH160_TEMPLATE, LEGACY_TEMPLATE, ORDINARY_CODE, ORDER, authorization, lock_for_commitment,
    lock_for_public_key, owner_commitment, recognize, recognize_template, sign_payment, sign_spend, unlocking_script,
)

TRUE = b'\x51'


def public_key(key):
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def sign_digest(key, digest):
    return key.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True))


class P384PaymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = (Node(os.environ['REGTEST_URL'], os.environ['REGTEST_COOKIE'])
                    if 'REGTEST_COOKIE' in os.environ else None)
        cls.key = ec.derive_private_key(7, CURVE)
        cls.public = public_key(cls.key)
        cls.lock = lock_for_public_key(cls.public)
        cls.funding = Transaction((Input(b'\x83' * 32, 0),), (Output(100_000, cls.lock),))
        cls.sponsor = Transaction((Input(b'\x84' * 32, 0),), (Output(10_000, TRUE),))

    def signer(self, digest):
        return sign_digest(self.key, digest)

    def spend(self, outputs, version=2):
        return Transaction((Input(self.sponsor.txid_wire(), 0), Input(self.funding.txid_wire(), 0)),
                           tuple(outputs), version=version)

    def authorize(self, transaction, flag=0x41):
        return sign_spend(transaction, 1, self.funding.serialize(), self.public, self.signer, sighash=flag)

    def check(self, tx, parents, verdicts, *, chronicle=True):
        if chronicle:
            self.assertIs(chain_verdict(tx, parents), all(verdicts))
        if self.node:
            heights = None if chronicle else {'spend_height': 1, 'utxo_heights': (1,) * len(tx.inputs)}
            self.assertEqual(self.node.verdicts(tx, parents, **(heights or {})), verdicts)

    def test_commitment_and_signer_preflight(self):
        commitment = owner_commitment(self.public)
        self.assertEqual(commitment, new('ripemd160', sha256(self.public).digest()).digest())
        self.assertEqual(lock_for_commitment(commitment), self.lock)
        self.assertEqual(recognize(self.lock), commitment)
        self.assertIsNone(recognize(self.lock + b'\x61'))
        self.assertIsNone(recognize(self.lock[:-1] + b'\x61'))
        with self.assertRaises(ValueError):
            owner_commitment(b'\x04' + bytes(96))
        tx = self.spend((Output(90_000, TRUE),))
        wrong_owner = public_key(ec.derive_private_key(11, CURVE))
        with self.assertRaisesRegex(ValueError, 'funding output does not match'):
            sign_spend(tx, 1, self.funding.serialize(), wrong_owner,
                       lambda _: self.fail('wrong owner reached the signer'))
        with self.assertRaisesRegex(ValueError, 'funding outpoint mismatch'):
            sign_spend(tx, 1, self.sponsor.serialize(), self.public,
                       lambda _: self.fail('wrong parent reached the signer'))

    def test_canonical_lock_layout(self):
        versions = Path(__file__).resolve().parents[1] / 'versions'
        for template in (CURRENT_TEMPLATE, HASH160_TEMPLATE, LEGACY_TEMPLATE):
            with self.subTest(template=template):
                layout = json.loads((versions / template / 'layout.json').read_text())
                width = layout['owner_bytes']
                zero_lock = lock_for_commitment(bytes(width), template=template)
                offset = layout['owner_offset']
                end = offset + width
                self.assertEqual(len(zero_lock), layout['lock_bytes'])
                self.assertEqual(sha256(zero_lock).hexdigest(), layout['zero_owner_sha256'])
                owner = owner_commitment(self.public, template=template)
                actual = lock_for_public_key(self.public, template=template)
                self.assertEqual(actual, zero_lock[:offset] + owner + zero_lock[end:])
                self.assertEqual(recognize_template(actual), (template, owner))
                self.assertEqual(ORDINARY_CODE.hex(), layout['ordinary_script_code'])
                self.assertEqual(COMPANION_CODE.hex(), layout['companion_script_code'])
                opcode = b'\xa8' if template == LEGACY_TEMPLATE else b'\xa9'
                self.assertEqual(zero_lock[offset - 2:offset], opcode + bytes([width]))
        with self.assertRaisesRegex(ValueError, '20-byte owner'):
            lock_for_commitment(bytes(32))

    def test_legacy_output_can_still_be_spent(self):
        for template in (HASH160_TEMPLATE, LEGACY_TEMPLATE):
            with self.subTest(template=template):
                legacy = lock_for_public_key(self.public, template=template)
                parent = replace(self.funding, outputs=(replace(self.funding.outputs[0], script=legacy),))
                signed = sign_payment(parent.serialize(), 0, (Output(98_000, TRUE),), 2_000, self.public, self.signer)
                self.check(signed, (parent,), [True])

    def test_single_input_cross_hash_and_high_s(self):
        outputs = (Output(98_000, TRUE),)
        unsigned = Transaction((Input(self.funding.txid_wire(), 0),), outputs)
        auth = authorization(unsigned, 0, 100_000)
        message = sha256(auth.preimage).digest()
        # Android SHA256withECDSA hashes SHA256(preimage) once more inside its signer.
        der = self.key.sign(message, ec.ECDSA(hashes.SHA256(), deterministic_signing=True))
        r, s = utils.decode_dss_signature(der)
        high_s = utils.encode_dss_signature(r, max(s, ORDER - s))
        def external_signer(digest):
            self.assertEqual(digest, auth.digest())
            return high_s

        signed = sign_payment(self.funding.serialize(), 0, outputs, 2_000, self.public, external_signer)
        self.assertEqual(unlocking_script(auth, self.public, high_s), signed.inputs[0].script)
        self.check(signed, (self.funding,), [True])
        self.check(signed, (self.funding,), [True], chronicle=False)
        start = len(push(auth.preimage)) + 2  # OP_PUSHDATA1 and the 193-byte length.
        payload = signed.inputs[0].script[start:-1]
        self.assertEqual(len(payload), 193)
        inverse = int.from_bytes(payload[-48:], 'little')
        self.assertTrue(0 < inverse <= ORDER // 2)
        redundant = payload[:-48] + (ORDER - inverse).to_bytes(48, 'little')
        self.check(unsigned.with_script(0, auth.witness(redundant)), (self.funding,), [False])
        with self.assertRaisesRegex(ValueError, 'invalid P-384 signature'):
            triple_hash = self.key.sign(auth.digest(), ec.ECDSA(hashes.SHA256()))
            unlocking_script(auth, self.public, triple_hash)

    def test_all_paired_modes_and_unpaired_single(self):
        parents = (self.sponsor, self.funding)
        paired = (Output(5_000, TRUE), Output(92_000, self.lock))
        unpaired = (Output(92_000, TRUE),)
        cases = [(flag, paired) for flag in sorted(SIGHASH_TYPES)]
        cases += [(flag, unpaired) for flag in (0x43, 0x63, 0xc3, 0xe3)]
        for version, (flag, outputs) in product((1, 2), cases):
            with self.subTest(version=version, flag=hex(flag), outputs=len(outputs)):
                signed = self.authorize(self.spend(outputs, version), flag)
                self.check(signed, parents, [True, True])

    def test_sighash_output_scope_and_wrong_binding(self):
        parents = (self.sponsor, self.funding)
        outputs = (Output(5_000, TRUE), Output(92_000, TRUE))
        for flag in (0x41, 0x42, 0x43, 0x61, 0x62, 0x63):
            with self.subTest(flag=hex(flag)):
                signed = self.authorize(self.spend(outputs), flag)
                changed_other = replace(signed, outputs=(Output(4_000, TRUE), outputs[1]))
                changed_current = replace(signed, outputs=(outputs[0], Output(91_000, TRUE)))
                self.check(changed_other, parents, [True, flag & 31 != 1])
                self.check(changed_current, parents, [True, flag & 31 == 2])

        signed = self.authorize(self.spend(outputs))
        # Both engines must enforce the exact three-element witness shape.
        extra = signed.with_script(1, push(b'extra') + signed.inputs[1].script)
        self.check(extra, parents, [True, False])

    def test_anyonecanpay_allows_a_later_sponsor_input(self):
        output = Output(98_000, TRUE)
        original = Transaction((Input(self.funding.txid_wire(), 0),), (output,))
        parents = (self.funding, self.sponsor)
        for flag, permits_sponsor in ((0x41, False), (0xc1, True), (0x61, False), (0xe1, True)):
            with self.subTest(flag=hex(flag)):
                signed = sign_spend(original, 0, self.funding.serialize(), self.public, self.signer, sighash=flag)
                sponsored = replace(signed, inputs=(*signed.inputs, Input(self.sponsor.txid_wire(), 0)))
                self.check(sponsored, parents, [permits_sponsor, True])
