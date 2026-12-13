"""Replay independently supplied block data with genuine signed BSV transfers."""

from copy import deepcopy
from hashlib import sha256
from importlib.util import find_spec
import os
from pathlib import Path
import sys
import unittest

from test_bsv_coverage import block, hash256, tx


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from yns_bsv_transfer import build_transfer, replay_transfers
from yns_fourthgraph import _backend, assemble, build, validate_inputs


CHECKOUT = os.environ.get("YNS_4THGRAPH_CHECKOUT")
HAS_CRYPTOGRAPHY = find_spec("cryptography") is not None
CURVE_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def _keys(scalar):
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    secret = ec.derive_private_key(scalar, ec.SECP256K1())
    public = secret.public_key().public_bytes(Encoding.X962, PublicFormat.CompressedPoint)
    return secret, public


def _signed_unlock(secret, request):
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    from cryptography.hazmat.primitives.hashes import SHA256

    digest = bytes.fromhex(request["digest_hex"])
    signed = secret.sign(digest, ec.ECDSA(utils.Prehashed(SHA256())))
    r, s = utils.decode_dss_signature(signed)
    signature = utils.encode_dss_signature(r, min(s, CURVE_ORDER - s)) + bytes([request["sighash"]])
    return (bytes([len(signature)]) + signature).hex()


@unittest.skipUnless(CHECKOUT and HAS_CRYPTOGRAPHY, "set YNS_4THGRAPH_CHECKOUT and install cryptography")
class TransferReplayTests(unittest.TestCase):
    def setUp(self):
        self.tx_api, self.payments = _backend(CHECKOUT, ("transaction", "native_payments"))
        self.owner, owner_key = _keys(1)
        self.winner, self.winner_key = _keys(2)
        self.later, self.later_key = _keys(3)
        self.funder, fund_key = _keys(4)
        self.fund_lock = self.payments.p2pk_lock(fund_key)
        self.lease_parent = tx(bytes([1]) * 32, 7, value=1_000, lock=self.payments.p2pk_lock(owner_key))
        self.fund_parent = tx(bytes([2]) * 32, 8, value=2_000, lock=self.fund_lock)
        self.second_fund = tx(bytes([3]) * 32, 9, value=2_000, lock=self.fund_lock)
        self.anchor = bytes([42]) * 32
        self.checkpoint = {"block_hash": self.anchor[::-1].hex(), "height": 1_000_000}
        self.lease = {
            "namespace": sha256(b"namespace").hexdigest(),
            "name": "pay.mo",
            "generation": 7,
            "expiry_height": self.checkpoint["height"] + 20,
            "zone_root": sha256(b"zone").hexdigest(),
            "owner": owner_key.hex(),
            "outpoint": {"txid": hash256(self.lease_parent)[::-1].hex(), "vout": 0},
            "satoshis": 1_000,
        }

    def _plan(self, lease=None, parent=None, key=None, funding=None):
        return build_transfer(
            self.lease if lease is None else lease,
            (self.lease_parent if parent is None else parent).hex(),
            (self.winner_key if key is None else key).hex(),
            CHECKOUT,
            funding=[{"previous_transaction_hex": (self.fund_parent if funding is None else funding).hex(), "vout": 0}],
            fee_satoshis=100, change_script_hex=self.fund_lock.hex(),
        )

    def _assemble(self, intent, *secrets, candidate=None):
        report = build(intent, CHECKOUT) if candidate is None else candidate
        unlocks = [
            _signed_unlock(secret, request)
            for secret, request in zip(secrets, report["signing_requests"], strict=True)
        ]
        return assemble(intent, unlocks, CHECKOUT)

    def _scan(self, *blocks, lease=None):
        selected = []
        transaction_counts = {}
        previous = self.anchor
        for index, transactions in enumerate(blocks, 1):
            raw = [tx(unlock=bytes([1, 10 + index]))]
            raw.extend(bytes.fromhex(item) for item in transactions)
            selection, previous = block(previous, raw, index)
            selected.append(selection)
            transaction_counts[previous[::-1].hex()] = len(raw)
        return replay_transfers(
            self.lease if lease is None else lease, selected, CHECKOUT,
            checkpoint=self.checkpoint, target=previous[::-1].hex(), transaction_counts=transaction_counts,
        )

    def test_follow_unannounced_owner_changes_through_two_confirmed_blocks(self):
        plan = self._plan()
        carrier, marker = plan["intent"]["outputs"]
        self.assertEqual(carrier["satoshis"], self.lease["satoshis"])
        self.assertEqual(marker["satoshis"], 0)
        marker_script = bytes.fromhex(marker["script_hex"])
        self.assertEqual(marker_script[:8], b"\x00\x6a\x25YNST\x01")
        self.assertEqual(len(marker_script), 40)

        first = self._assemble(plan["intent"], self.owner, self.funder, candidate=plan["candidate"])
        receipt = self._scan([first["transaction_hex"]])
        after_first = self.lease | {
            "owner": self.winner_key.hex(), "outpoint": {"txid": first["txid"], "vout": 0},
        }
        self.assertEqual(receipt["status"], "current")
        self.assertEqual(receipt["lease"], after_first)

        next_plan = self._plan(after_first, bytes.fromhex(first["transaction_hex"]), self.later_key, self.second_fund)
        second = self._assemble(next_plan["intent"], self.winner, self.funder, candidate=next_plan["candidate"])
        receipt = self._scan([first["transaction_hex"]], [second["transaction_hex"]])
        self.assertEqual(receipt["lease"], self.lease | {
            "owner": self.later_key.hex(), "outpoint": {"txid": second["txid"], "vout": 0},
        })
        self.assertEqual([event["spending_txid"] for event in receipt["events"]], [first["txid"], second["txid"]])
        self.assertEqual(receipt["target_height"], self.checkpoint["height"] + 2)
        self.assertEqual(self._scan([first["transaction_hex"], second["transaction_hex"]])["lease"], receipt["lease"])

    def test_copying_the_marker_without_spending_lease_does_not_change_state(self):
        intent = deepcopy(self._plan()["intent"])
        intent["inputs"].pop(0)
        impostor = self._assemble(intent, self.funder)
        receipt = self._scan([impostor["transaction_hex"]])
        self.assertEqual(receipt["lease"], self.lease)
        self.assertEqual(receipt["events"], [])

    def test_spent_without_successor_stays_spent_even_if_marker_appears_later(self):
        valid = self._plan()["intent"]
        burn_intent = {
            "inputs": valid["inputs"][:1],
            "outputs": [{"script_hex": self.fund_lock.hex(), "satoshis": self.lease["satoshis"] - 100}],
        }
        burn = self._assemble(burn_intent, self.owner)
        impostor = self._assemble(valid | {"inputs": valid["inputs"][1:]}, self.funder)
        receipt = self._scan([burn["transaction_hex"]], [impostor["transaction_hex"]])
        self.assertEqual(receipt["status"], "spent_without_successor")
        self.assertIsNone(receipt["lease"])
        self.assertEqual(len(receipt["events"]), 1)
        event = receipt["events"][0]
        self.assertEqual(event["spending_txid"], burn["txid"])
        self.assertEqual(event["reason"], "missing_transfer_outputs")
        self.assertIsNone(event["successor_outpoint"])

    def test_cannot_replace_actual_p2pk_key_or_rebind_generation_and_zone(self):
        authorized = self._plan()["intent"]
        modified = deepcopy(authorized)
        modified["outputs"][0]["script_hex"] = self.payments.p2pk_lock(self.later_key).hex()
        different_key = self._assemble(modified, self.owner, self.funder)
        result = self._scan([different_key["transaction_hex"]])
        self.assertEqual(result["events"][0]["reason"], "transfer_marker_mismatch")

        original = self._assemble(authorized, self.owner, self.funder)
        for key, value in (
            ("generation", self.lease["generation"] + 1),
            ("expiry_height", self.lease["expiry_height"] + 1),
            ("namespace", "41" * 32),
            ("zone_root", "42" * 32),
            ("name", "other.mo"),
        ):
            with self.subTest(field=key):
                result = self._scan([original["transaction_hex"]], lease=self.lease | {key: value})
                self.assertEqual(result["status"], "spent_without_successor")
                self.assertEqual(result["events"][0]["reason"], "transfer_marker_mismatch")

    def test_unspendable_key_and_wrong_owner_signature_do_not_qualify_as_transfers(self):
        plan = self._plan()
        forged = self._assemble(plan["intent"], self.later, self.funder, candidate=plan["candidate"])
        result = self._scan([forged["transaction_hex"]])
        self.assertEqual(result["events"][0]["reason"], "invalid_owner_authorization")

        impossible = deepcopy(plan["intent"])
        impossible["outputs"][0]["script_hex"] = "2102" + "ff" * 32 + "ac"
        result = self._scan([self._assemble(impossible, self.owner, self.funder)["transaction_hex"]])
        self.assertEqual(result["events"][0]["reason"], "invalid_successor_output")

    def test_original_signature_does_not_authorize_a_different_owner_and_marker(self):
        plan = self._plan()
        signed = self._assemble(plan["intent"], self.owner, self.funder)
        original = self.tx_api.Transaction.parse(bytes.fromhex(signed["transaction_hex"]))
        modified = self._plan(key=self.later_key)
        requests = modified["candidate"]["signing_requests"]
        unlocks = [original.inputs[0].script.hex(), _signed_unlock(self.funder, requests[1])]
        result = self._scan([assemble(modified["intent"], unlocks, CHECKOUT)["transaction_hex"]])
        self.assertEqual(result["status"], "spent_without_successor")
        self.assertEqual(result["events"][0]["reason"], "invalid_owner_authorization")

    def test_does_not_adopt_outputs_under_an_owner_signature_that_ignores_them(self):
        plan = self._plan()
        candidate = self.tx_api.Transaction.parse(bytes.fromhex(plan["candidate"]["unsigned_transaction_hex"]))
        previous = self.tx_api.Transaction.parse(self.lease_parent).outputs[0]
        sighash = self.tx_api.SIGHASH_NONE | self.tx_api.FORKID
        unsigned_preimage = self.tx_api.preimage_forkid(candidate, 0, previous.value, previous.script, sighash)
        owner_request = {"sighash": sighash, "digest_hex": hash256(unsigned_preimage).hex()}
        funding_request = plan["candidate"]["signing_requests"][1]
        unlocks = [_signed_unlock(self.owner, owner_request), _signed_unlock(self.funder, funding_request)]
        actual = assemble(plan["intent"], unlocks, CHECKOUT)
        if os.environ.get("YNS_TEST_CHAIN_GANG"):
            context = {"utxo_heights": [999_999, 999_999], "spend_height": 1_000_001, "activation_height": 943_816}
            validation = validate_inputs(plan["intent"], actual["transaction_hex"], context, CHECKOUT)
            self.assertEqual(validation["input_validation"]["status"], "accepted")
        result = self._scan([actual["transaction_hex"]])
        self.assertEqual(result["status"], "spent_without_successor")
        self.assertEqual(result["events"][0]["reason"], "invalid_owner_authorization")

    def test_range_requires_anchor_and_preserves_expiry_boundary(self):
        lease = self.lease | {"expiry_height": self.checkpoint["height"] + 1}
        self.assertEqual(self._scan(lease=lease)["status"], "current")
        self.assertEqual(self._scan([], lease=lease)["status"], "expired")
        plan = self._plan(lease=lease)
        signed = self._assemble(plan["intent"], self.owner, self.funder)
        result = self._scan([signed["transaction_hex"]], lease=lease)
        self.assertEqual(result["events"][0]["reason"], "lease_expired_at_spend")
        raw = [tx(), bytes.fromhex(signed["transaction_hex"])]
        unrelated, end = block(bytes([43]) * 32, raw, 1)
        target = end[::-1].hex()
        with self.assertRaisesRegex(ValueError, "do not connect"):
            replay_transfers(
                lease, [unrelated], CHECKOUT, checkpoint=self.checkpoint,
                target=target, transaction_counts={target: len(raw)},
            )

    def test_builder_checks_actual_previous_output(self):
        with self.assertRaisesRegex(ValueError, "established lease outpoint"):
            self._plan(parent=self.second_fund)
        with self.assertRaisesRegex(ValueError, "lease value or P2PK"):
            self._plan(lease=self.lease | {"satoshis": self.lease["satoshis"] - 1})

    @unittest.skipUnless(os.environ.get("YNS_TEST_CHAIN_GANG"), "set YNS_TEST_CHAIN_GANG for pinned chain-gang")
    def test_chain_gang_checks_genuine_and_incorrect_signatures(self):
        context = {"utxo_heights": [999_999, 999_999], "spend_height": 1_000_001, "activation_height": 943_816}
        plan = self._plan()
        for signer, expected in ((self.owner, "accepted"), (self.later, "rejected")):
            with self.subTest(expected=expected):
                result = self._assemble(plan["intent"], signer, self.funder, candidate=plan["candidate"])
                receipt = validate_inputs(plan["intent"], result["transaction_hex"], context, CHECKOUT)
                self.assertEqual(receipt["input_validation"]["status"], expected, receipt["input_validation"])


if __name__ == "__main__":
    unittest.main()
