"""Build unsigned Testnet setup with synthetic confirmed-output evidence."""

from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
from shutil import which
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, preimage_all


PEER = Path(__file__).resolve().parents[1] / "projects" / "poker" / "peer"
CLI = which("4thg")
KEYS = (
    "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798",
    "02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5",
)


@unittest.skipUnless(CLI and find_spec("wasmtime") and find_spec("cryptography"), "requires 4thg and Poker Python dependencies")
class PokerTestnetSetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(sys, "path", [str(PEER), *sys.path]):
            import funded
            import testnet_chain

        cls.setup = funded
        cls.chain = testnet_chain
        cls.roster = tuple({"identity_key": key, "payout_script": funded.payee(key).hex()} for key in KEYS)

    def coin(self, parent, index):
        return self.chain.ConfirmedCoin(
            Outpoint(parent.txid_wire(), index),
            self.chain.ConfirmedSpend(parent.txid(), parent, "ca" * 32, 1_344_309),
            parent.outputs[index],
        )

    def grant(self, seat, satoshis, *, index=0):
        output = Output(satoshis, self.setup.payee(KEYS[seat]))
        parent = Transaction((Input(bytes([seat + 1]) * 32, 0),), (Output(1000, b"\x51"),) * index + (output,))
        return self.coin(parent, index)

    def setUp(self):
        self.grants = (self.grant(0, 262_000, index=1), self.grant(1, 261_000))

    def fund(self, grants, *, fund_fee=1000, activate_fee=2000):
        return self.setup.testnet_fund_candidate(CLI, self.roster, grants, fund_fee=fund_fee,
                                               activate_fee=activate_fee)

    def test_fund_reuses_old_multisig_script_and_preserves_seat_order(self):
        draft, preimages = self.fund(self.grants)
        inputs = tuple(Input(coin.outpoint.txid, coin.outpoint.vout) for coin in self.grants)
        self.assertEqual(draft.inputs, inputs)
        multisig = b"\x52" + b"".join(push(bytes.fromhex(key)) for key in KEYS) + b"\x52\xae"
        self.assertEqual(draft.outputs, (Output(522_000, multisig),))
        self.assertEqual(1000, sum(coin.output.value for coin in self.grants) - draft.outputs[0].value)
        self.assertEqual(preimages, tuple(preimage_all(draft, index, coin.output.value, coin.output.script)
                                          for index, coin in enumerate(self.grants)))
        self.assertTrue(all(item.endswith(b"\x41\x00\x00\x00") for item in preimages))

        source = self.grants[1].parent.transaction
        legacy = self.setup.fund_candidate(CLI, source, self.setup.compiler_inputs(self.roster))
        self.assertEqual(legacy.serialize(), Transaction(
            (Input(source.txid_wire(), 0),), (Output(source.outputs[0].value, multisig),),
        ).serialize())

    def test_fund_rejects_wrong_owners_duplicates_and_amounts(self):
        invalid = (
            (self.grants[::-1], "owner or stake"),
            ((self.grants[0], self.grants[0]), "duplicate"),
            ((self.grants[0], self.grant(1, 260_999)), "exactly"),
            ((self.grants[0], self.grant(1, 261_001)), "exactly"),
            ((self.grant(0, 263_001), self.grant(1, 259_999)), "owner or stake"),
            ((replace(self.grants[0], output=Output(262_001, self.grants[0].output.script)), self.grants[1]), "parent output"),
        )
        for grants, reason in invalid:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.fund(grants)
        for fee in (-1, True):
            with self.subTest(fee=fee), self.assertRaisesRegex(ValueError, "nonnegative integer"):
                self.fund(self.grants, fund_fee=fee)

    def test_activate_uses_confirmed_funds_txid_and_exact_playable_stake(self):
        fund, _ = self.fund(self.grants)
        # Synthetic witness bytes give the confirmed parent a different txid.
        signed = fund.with_script(0, b"\x51").with_script(1, b"\x52")
        confirmed = self.coin(signed, 0)
        script = self.setup.compile_forth(CLI, self.setup.PROJECT / "forth/preflop-lock.fth", "preflop-lock",
                                          self.setup.compiler_inputs(self.roster))
        compiled = SimpleNamespace(table=SimpleNamespace(keys=KEYS), activation=script)
        activate, preimage = self.setup.testnet_activate_candidate(fund, confirmed, compiled, activate_fee=2000)
        self.assertNotEqual(activate.inputs[0].txid, fund.txid_wire())
        self.assertEqual(activate.inputs, (Input(signed.txid_wire(), 0),))
        self.assertEqual(activate.outputs, (Output(520_000, script),))
        self.assertEqual(preimage, preimage_all(activate, 0, 522_000, fund.outputs[0].script))
        self.assertTrue(preimage.endswith(b"\x41\x00\x00\x00"))
        with self.assertRaisesRegex(ValueError, "Activate fee"):
            self.setup.testnet_activate_candidate(fund, confirmed, compiled, activate_fee=1999)
        with self.assertRaisesRegex(ValueError, "agreed unsigned candidate"):
            self.setup.testnet_activate_candidate(fund, self.coin(replace(signed, locktime=1), 0), compiled,
                                                 activate_fee=2000)


if __name__ == "__main__":
    unittest.main()
