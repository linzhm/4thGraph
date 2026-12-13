"""CR04 lifecycle and authority regressions against complete serialized inputs."""

import json
import lzma
from pathlib import Path
import unittest

from ecdsa import SECP256k1
from ecdsa.util import sigdecode_der, sigencode_der

from fourthgraph.bsv.transaction import Transaction
from projects.coloroot.protocol.spend import UTXO

from managed_controls import PACKET, TOKEN_SATS, ManagedFixture, replay_managed


class ManagedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report, cls.raw = replay_managed()

    def test_freeze_then_unfreeze_then_holder_payment_use_exact_successors(self):
        cases = self.report["cases"]
        lifecycle = [cases[label] for label in ("freeze", "unfreeze", "resumed-payment")]
        self.assertEqual([row["outputs"][0]["frozen"] for row in lifecycle], [True, False, False])
        self.assertEqual([row["outputs"][0]["sats"] for row in lifecycle], [TOKEN_SATS] * 3)
        self.assertEqual(lifecycle[0]["outputs"][0]["holder"], lifecycle[1]["outputs"][0]["holder"])
        self.assertNotEqual(lifecycle[1]["outputs"][0]["holder"], lifecycle[2]["outputs"][0]["holder"])
        for parent, successor in zip(lifecycle[:2], lifecycle[1:], strict=True):
            self.assertEqual(parent["outputs"][0]["outpoint"], successor["inputs"][0]["outpoint"])
        for slot, row in enumerate(lifecycle):
            self.assertEqual(row["chain_gang"]["inputs"], (True, True, True))
            self.assertEqual(row["inputs"][2]["sats"], 0)
            tx = Transaction.parse(bytes.fromhex(self.raw[row["txid"]]))
            self.assertEqual(tx.txid(), row["txid"])
            self.assertEqual(tx.inputs[2].vout, slot)
        self.assertEqual(len({row["inputs"][2]["outpoint"] for row in lifecycle}), 3)

    def test_negative_controls_reject_only_the_targeted_role(self):
        cases = self.report["cases"]
        management = ("wrong-manager", "holder-only", "freeze-twice", "unfreeze-active", "pay-while-frozen",
                      "changed-owner", "changed-amount", "changed-asset", "extra-token-output")
        for label in management:
            with self.subTest(label=label):
                self.assertEqual(cases[label]["chain_gang"]["inputs"], (False, True, True))
                self.assertFalse(cases[label]["chain_gang"]["full_transaction_accepted"])
        proof = cases["proof-candidate-mismatch"]
        self.assertEqual(proof["chain_gang"]["inputs"], (True, True, False))
        self.assertFalse(proof["chain_gang"]["full_transaction_accepted"])

    def test_cannot_apply_management_policy_to_the_archived_cr03_issuance(self):
        path = Path(__file__).resolve().parents[2] / "versions/v0.1.4/transactions.json.xz"
        with lzma.open(path, "rt", encoding="utf-8") as archive:
            raw = json.load(archive)["736afbef9544c1b534e0d62f9613407597d8f49841c0732b229be129ce91e3b6"]
        original = UTXO(Transaction.parse(bytes.fromhex(raw)), 0)
        fixture = ManagedFixture()
        with self.assertRaisesRegex(ValueError, "approved CR04 policy"):
            fixture.prepare(fixture.previous("historical sponsorship", original, 0), "freeze")

    def test_management_rejects_high_s_manager_authorization(self):
        fixture = ManagedFixture()
        coin = UTXO(fixture.funding("managed holder", fixture.token("alice")), 0)
        prepared = fixture.prepare(fixture.previous("managed sponsor", coin, 0), "freeze")
        order = SECP256k1.order
        r, s = sigdecode_der(fixture.sign(prepared.manager_request, "operator"), order)
        with self.assertRaisesRegex(ValueError, "manager vin 0.*low-S"):
            prepared.assemble(
                manager_signature=sigencode_der(r, order - s, order),
                sponsor_signature=fixture.sign(prepared.sponsor_request, "settle"),
                companion_signature=fixture.sign(prepared.companion_request, "review"),
                proof_packet=PACKET, proof_public_signals=prepared.public_signals,
            )


if __name__ == "__main__":
    unittest.main()
