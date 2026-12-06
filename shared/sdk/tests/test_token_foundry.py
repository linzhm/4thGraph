"""Inert Foundry interface and rc.5 receipt projection checks."""

from dataclasses import replace
from enum import Enum
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from foundry_receipt import payment_evidence, receipt_result
from shared.token_foundry import (
    Adapter, AdapterPin, CONTRACT_VERSION, Inclusion, Operation, Phase, ReceiptEvidence, TipSpend,
    UnsupportedCapability,
)


class FoundryTests(unittest.TestCase):
    pin = AdapterPin("inert", "a1" * 32, "b2" * 32)

    def test_discovery_and_fail_closed_dispatch(self):
        call = Mock(return_value={"prepared": "inert"})
        adapter = Adapter(self.pin, self.pin, {(Operation.TRANSFER, Phase.PREPARE): call})
        self.assertEqual(adapter.capabilities, ((Operation.TRANSFER, Phase.PREPARE),))
        for operation, phase in (("issue", "prepare"), ("transfer", "assemble"), ("receive", "validate"),
                                 ("freeze", "prepare"), ("unfreeze", "prepare"), ("burn", "prepare"),
                                 ("seize", "prepare"), ("admin", "prepare"), ("transfer", "other")):
            with self.subTest(operation=operation, phase=phase):
                with self.assertRaises(UnsupportedCapability) as result:
                    adapter.dispatch(operation, phase, {})
                self.assertEqual(result.exception.status, "UnsupportedCapability")
        call.assert_not_called()
        request = {"candidate": "inert"}
        self.assertEqual(adapter.dispatch("transfer", "prepare", request), {"prepared": "inert"})
        call.assert_called_once_with(request)

    def test_mismatched_pins_and_versions_are_rejected(self):
        for change in ({"protocol": "other"}, {"profile_sha256": "c3" * 32}, {"artifact_sha256": "d4" * 32},
                       {"project_abi": "unknown"}, {"contract_version": CONTRACT_VERSION + 1}):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    Adapter(self.pin, replace(self.pin, **change), {})
        for change in ({"project_abi": "unknown"}, {"contract_version": CONTRACT_VERSION + 1}):
            pin = replace(self.pin, **change)
            with self.assertRaises(ValueError):
                Adapter(pin, pin, {})

    def test_validation_returns_independent_claims(self):
        outpoint = f"{'12' * 32}:1"
        provenance = ReceiptEvidence(outpoint, provenance="proof")
        inclusion = ReceiptEvidence(outpoint, inclusion=Inclusion("inert-header-view", 2))
        observed = ReceiptEvidence(outpoint, spend=TipSpend("unspent", "34" * 32, "inert", "row-1"))
        adapter = Adapter(self.pin, self.pin, {
            (Operation.RECEIVE, Phase.VALIDATE): lambda request: provenance,
            (Operation.VERIFY, Phase.VALIDATE): lambda request: inclusion,
        })
        self.assertEqual(adapter.dispatch("receive", "validate", {}).provenance, "proof")
        self.assertIsNone(provenance.inclusion)
        self.assertEqual(adapter.dispatch("verify", "validate", {}).inclusion.confirmations, 2)
        self.assertIsNone(inclusion.provenance)
        self.assertIsNone(inclusion.spend)
        self.assertEqual(observed.spend.tip_hash, "34" * 32)
        self.assertIsNone(observed.inclusion)
        with self.assertRaises(ValueError):
            Adapter(self.pin, self.pin, {(Operation.RECEIVE, Phase.PREPARE): Mock()})
        invalid = Adapter(self.pin, self.pin, {(Operation.VERIFY, Phase.VALIDATE): lambda request: {}})
        with self.assertRaises(TypeError):
            invalid.dispatch("verify", "validate", {})

    def test_spv_rc5_receipt_projection(self):
        statuses = Enum("SpendStatus", ("UNKNOWN", "SPENT", "UNSPENT"))
        display_txid = bytes(range(32)).hex()
        payment = SimpleNamespace(transaction=SimpleNamespace(txid=lambda: display_txid),
                                  outpoint=bytes(range(32))[::-1] + (258).to_bytes(4, "little"),
                                  confirmations=3, fee=712, spend_status=statuses.UNKNOWN)
        outpoint = f"{display_txid}:258"
        for source in ("caller-selected-regtest-headers", "archived-regtest", "validating-testnet-node"):
            for status in statuses:
                with self.subTest(source=source, status=status):
                    payment.spend_status = status
                    self.assertEqual(payment_evidence(payment, source),
                                     ReceiptEvidence(outpoint, "script-replay", Inclusion(source, 3)))
                    self.assertEqual(receipt_result(payment, evidence=source), {
                        "outpoint": outpoint, "script": "verified", "inclusion": "verified", "confirmations": 3,
                        "current_spend": status.name.lower(), "fee_satoshis": 712, "evidence": source,
                    })

    def test_comparison_fixture_conserves_units_and_uses_distinct_merge_parents(self):
        with Path(__file__).with_name("token_foundry_lifecycle.json").open(encoding="utf-8") as source:
            fixture = json.load(source)
        self.assertEqual(fixture["contract_version"], CONTRACT_VERSION)
        live = {}
        for stage in fixture["sequence"]:
            if "receipt_for" in stage:
                self.assertEqual(stage["units"], live[stage["receipt_for"]])
                continue
            inputs = stage["inputs"]
            if stage["id"] == "merge":
                self.assertEqual(len(inputs), 2)
                self.assertEqual(len({name.split(":")[0] for name in inputs}), 2)
            if inputs:
                self.assertEqual(sum(live.pop(name) for name in inputs), sum(stage["outputs"].values()))
            live.update({f"{stage['id']}:{name}": units for name, units in stage["outputs"].items()})
        self.assertEqual(sum(live.values()), 70)


if __name__ == "__main__":
    unittest.main()
