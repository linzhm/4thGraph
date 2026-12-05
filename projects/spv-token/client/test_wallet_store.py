"""Check exact receipt storage and reviewer-selected chain observations."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from proof_lineage import MANAGED_STATE
from shared.transaction import hash256
from test_spv_payment import GENESIS, child_header
from wallet_store import chain_status, import_coin, show_coin


TXID = "35" * 32
OUTPOINT = TXID + ":0"
VERIFIED = {"outpoint": OUTPOINT, "units": 18, "profile_sha256": "ab" * 32, "frozen": False,
            "network": "regtest", "stages": [{"replay_height": 1}]}
POLICY = {"network": "regtest", "state_encoding": MANAGED_STATE}
EXPECTED = {"kind": "token", "outpoint": OUTPOINT}


def chain_view(*, observation=True):
    block = child_header(GENESIS, bytes.fromhex(TXID)[::-1])
    tip = hash256(block)[::-1].hex()
    view = {"network": "regtest", "headers": [GENESIS.hex(), block.hex()], "tip_hash": tip,
            "proof": {"block_hash": tip, "index": 0, "leaf_count": 1, "siblings": []},
            "observation_source": "reviewer-regtest"}
    if observation:
        view["observation"] = {"network": "regtest", "tip_hash": tip, "outpoint": OUTPOINT, "source": "reviewer-regtest",
                               "evidence_id": "available-at-selected-tip", "status": "unspent"}
    return view


class WalletStoreTests(unittest.TestCase):
    def test_restore_exact_outpoint_and_original_material_after_duplicate(self):
        with TemporaryDirectory() as directory, patch("wallet_store.verify_lineage", return_value=VERIFIED) as replay:
            path = Path(directory) / "wallet.sqlite"
            self.assertEqual(import_coin(path, POLICY, EXPECTED, [{"first": True}])["wallet_import"], "added")
            self.assertEqual(import_coin(path, POLICY, EXPECTED, [{"first": False}])["wallet_import"], "already_known")
            with self.assertRaisesRegex(ValueError, "not in this wallet"):
                show_coin(path, TXID + ":1")
            self.assertEqual(show_coin(path, OUTPOINT)["units"], 18)
            self.assertEqual(replay.call_args.args[2], [{"first": True}])

    def test_spend_observations_are_bound_to_outpoint_source_and_tip(self):
        view = chain_view()
        verified = chain_status(VERIFIED, view)
        self.assertEqual((verified["confirmations"], verified["current_spend"]), (1, "unspent"))
        self.assertTrue(verified["spendable_at_selected_tip"])
        self.assertFalse(chain_status(dict(VERIFIED, frozen=True), view)["spendable_at_selected_tip"])
        missing = chain_status(VERIFIED, chain_view(observation=False))
        self.assertEqual((missing["inclusion"], missing["current_spend"]), ("verified", "unknown"))
        for field, key, value in (("wrong_outpoint", "outpoint", TXID + ":1"),
                                  ("source_not_accepted", "source", "payment-sender"),
                                  ("different_tip", "tip_hash", "00" * 32)):
            with self.subTest(field=field):
                result = chain_status(VERIFIED, dict(view, observation=dict(view["observation"], **{key: value})))
                self.assertEqual((result["observation_scope"], result["current_spend"]), (field, "unknown"))
                self.assertFalse(result["spendable_at_selected_tip"])
        later = child_header(bytes.fromhex(view["headers"][-1]), bytes(32))
        changed = dict(view, headers=[*view["headers"], later.hex()], tip_hash=hash256(later)[::-1].hex())
        self.assertEqual(chain_status(VERIFIED, changed)["current_spend"], "unknown")
        changed["observation"] = dict(view["observation"], tip_hash=changed["tip_hash"], status="spent")
        spent = chain_status(VERIFIED, changed)
        self.assertEqual((spent["confirmations"], spent["current_spend"]), (2, "spent"))
        self.assertFalse(spent["spendable_at_selected_tip"])

    def test_fork_demotes_inclusion(self):
        view = chain_view()
        fork = child_header(GENESIS, bytes(32))
        longer = child_header(fork, bytes(32))
        reorg = dict(view, headers=[GENESIS.hex(), fork.hex(), longer.hex()], tip_hash=hash256(longer)[::-1].hex())
        result = chain_status(VERIFIED, reorg)
        self.assertEqual((result["inclusion"], result["confirmations"], result["current_spend"]),
                         ("block_not_on_view", None, "unknown"))
