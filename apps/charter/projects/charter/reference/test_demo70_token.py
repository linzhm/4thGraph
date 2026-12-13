"""Charter state encoding checks with inert locks."""

from hashlib import sha256
from unittest import TestCase

from demo70_token import TokenState, burn_record, decode_state, successor_script
from managed_lifecycle import successor
from proof_lineage import token_state


OWNER = bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
CODE = bytes.fromhex("51")
CODE_HASH = sha256(CODE).digest()


class Demo70TokenTest(TestCase):
    def test_active_successor_keeps_exact_script_code(self):
        lock = successor_script(CODE, OWNER, 18)
        self.assertEqual(lock, b"\x22" + OWNER + b"\x12\xab" + CODE)
        self.assertEqual(decode_state(lock, CODE_HASH, managed=False, active_only=True),
                         TokenState(OWNER, 18, None))

    def test_managed_freeze_bit_is_distinct_from_units(self):
        active = successor_script(CODE, OWNER, 18)
        frozen = successor_script(CODE, OWNER, 18, frozen=True)
        self.assertEqual(frozen, b"\x22" + OWNER + b"\x92\xab" + CODE)
        self.assertEqual(decode_state(active, CODE_HASH, managed=True), TokenState(OWNER, 18, False))
        self.assertEqual(decode_state(frozen, CODE_HASH, managed=True), TokenState(OWNER, 18, True))
        self.assertEqual(decode_state(frozen, CODE_HASH, managed=False), TokenState(OWNER, 146, None))

    def test_rejects_unselected_code_and_out_of_range_units(self):
        lock = successor_script(CODE, OWNER, 18)
        with self.assertRaisesRegex(ValueError, "pinned token Script"):
            decode_state(lock, sha256(b"different code").digest(), managed=True)
        for units, managed in ((0, True), (71, True), (71, False)):
            with self.subTest(units=units, managed=managed):
                with self.assertRaisesRegex(ValueError, "integer between 1 and 70"):
                    decode_state(successor_script(CODE, OWNER, units), CODE_HASH, managed=managed, active_only=True)

    def test_burn_record_preserves_domain_policy_and_quantity_bytes(self):
        policy = bytes(range(32))
        record = b"4thGraph/demo70/burn/v1\0" + policy + b"\x09"
        self.assertEqual(burn_record(policy, 9), b"\x00\x6a" + bytes([len(record)]) + record)

    def test_wallet_builder_and_lineage_reader_share_the_codec(self):
        output = successor(CODE, OWNER, 18, 600, frozen=True)
        self.assertEqual(output.value, 600)
        self.assertEqual(output.script, b"\x22" + OWNER + b"\x92\xab" + CODE)
        self.assertEqual(token_state(output, CODE_HASH, managed=True),
                         {"owner": OWNER.hex(), "units": 18, "frozen": True})
        self.assertEqual(token_state(output, CODE_HASH, managed=False),
                         {"owner": OWNER.hex(), "units": 146})
