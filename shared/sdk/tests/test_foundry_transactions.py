"""Test synthetic Foundry construction and its protocol hand-off."""
from dataclasses import replace
from unittest import TestCase

from foundry_transactions import (
    Contribution, Destination, FEE_SATS, FixtureError, Source, TOTAL_UNITS,
    burn_scenario, freeze, issue_scenario, measure, prepare_adapter, report,
    transfer_scenario, run_protocol_case, ProtocolCase,
)
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase, UnsupportedCapability


PIN = AdapterPin("inert-recorder", "11" * 32, "22" * 32)


class FoundryTransactionFixtureTests(TestCase):
    def test_shapes_preserve_units_and_report_unsigned_costs(self):
        rows = report()["cases"]
        self.assertEqual([row["name"] for row in rows], [
            "transfer-1-1", "transfer-1-2", "transfer-2-1", "transfer-2-2", "transfer-4-4", "issue", "burn",
        ])
        self.assertEqual([row["unsigned_candidate_bytes"] for row in rows[:5]], [180, 224, 221, 265, 435])
        self.assertEqual([row["unsigned_delta_from_1_to_1"] for row in rows[:5]], [0, 44, 41, 85, 255])
        for row in rows[:5]:
            self.assertEqual((row["token_input_units"], row["token_output_units"], row["fee_sats"]),
                             (TOTAL_UNITS, TOTAL_UNITS, FEE_SATS))
            self.assertEqual(row["adapter_status"], "adapter_not_provided")
            self.assertEqual(row["token_units_source"], "synthetic_metadata")
            self.assertEqual(row["output_commitment_source"], "synthetic_metadata")
            self.assertIsNone(row["proof_bytes"])
            self.assertIsNone(row["settlement_bytes"])
        self.assertEqual((rows[5]["minted_units"], rows[5]["token_output_units"]), (TOTAL_UNITS, TOTAL_UNITS))
        self.assertEqual((rows[6]["burned_units"], rows[6]["token_input_units"]), (TOTAL_UNITS, TOTAL_UNITS))

    def test_contribution_order_and_greater_m_by_n(self):
        for m, n in ((4, 4), (5, 7)):
            scenario = transfer_scenario(m, n)
            candidate = freeze(scenario)
            reversed_candidate = freeze(replace(scenario, contributions=tuple(reversed(scenario.contributions))))
            self.assertEqual(candidate.transaction.serialize(), reversed_candidate.transaction.serialize())
            self.assertEqual((len(candidate.sources), len(candidate.destinations)), (m, n))
            for index, source in enumerate(candidate.sources):
                txin = candidate.transaction.inputs[index]
                self.assertEqual(txin.txid, source.parent.txid_wire())
                self.assertEqual(txin.vout, source.vout)
            self.assertEqual(sum(x.units for x in candidate.sources), sum(x.units for x in candidate.destinations))

    def test_parent_coverage_metadata_rejected_before_construction(self):
        scenario = transfer_scenario(1, 1)
        first = scenario.contributions[0]
        for coverage in ("no_outputs", "unknown"):
            source = replace(first.sources[0], output_coverage=coverage)
            modified = replace(scenario, contributions=(replace(first, sources=(source,)),) + scenario.contributions[1:])
            with self.assertRaisesRegex(FixtureError, "output commitment"):
                freeze(modified)

    def test_rejects_duplicate_outpoint_and_position(self):
        scenario = transfer_scenario(2, 1)
        source = scenario.contributions[0].sources[0]
        part = scenario.contributions[1]
        duplicated = replace(source, index=1)
        scenario = replace(scenario, contributions=(scenario.contributions[0], replace(part, sources=(duplicated,))) + scenario.contributions[2:])
        with self.assertRaisesRegex(FixtureError, "duplicate source outpoint"):
            freeze(scenario)
        duplicate_position = replace(duplicated, index=0)
        scenario = replace(scenario, contributions=(scenario.contributions[0], replace(part, sources=(duplicate_position,))) + scenario.contributions[2:])
        with self.assertRaisesRegex(FixtureError, "positions"):
            freeze(scenario)

    def test_sdk_prepare_uses_protocol_projection_and_rejects_unsupported(self):
        for scenario in (transfer_scenario(1, 1), issue_scenario(), burn_scenario()):
            candidate = freeze(scenario)
            requests = []
            key = (scenario.operation, Phase.PREPARE)
            adapter = Adapter(PIN, PIN, {key: lambda request: requests.append(request) or {"recorded": True}})
            def project(plan):
                return {"raw": plan.transaction.serialize(), "parents": tuple(x.parent.serialize() for x in plan.sources)}
            self.assertEqual(prepare_adapter(candidate, adapter, project), {"recorded": True})
            self.assertEqual(requests[0]["raw"], candidate.transaction.serialize())
            self.assertEqual(len(requests[0]["parents"]), len(candidate.sources))
            with self.assertRaises(UnsupportedCapability):
                prepare_adapter(candidate, Adapter(PIN, PIN, {}), lambda _: self.fail("unsupported projection was called"))


class FoundryProtocolCaseTests(TestCase):
    def test_native_request_callback_gets_only_abstract_shape(self):
        for scenario in (transfer_scenario(2, 2), issue_scenario(), burn_scenario()):
            observed = []
            native_result = {"status": "native_decision", "detail": "kept verbatim"}
            adapter = Adapter(PIN, PIN, {(scenario.operation, Phase.PREPARE):
                                        lambda request: observed.append(request) or native_result})
            def build_request(shape):
                self.assertIsInstance(shape, ProtocolCase)
                self.assertFalse(hasattr(shape, "transaction"))
                self.assertFalse(hasattr(shape, "sources"))
                return {"protocol_owned": "request", "shape": shape}
            result = run_protocol_case(adapter, scenario, build_request)
            self.assertEqual(result["status"], "result_returned")
            self.assertIs(result["result"], native_result)
            self.assertEqual(observed[0]["shape"].operation, scenario.operation)
            self.assertEqual(sum(observed[0]["shape"].input_units) + scenario.minted,
                             sum(observed[0]["shape"].output_units) + scenario.burned)

    def test_missing_and_unsupported_do_not_build_request(self):
        scenario = transfer_scenario(1, 1)
        def forbidden(_):
            self.fail("request must not be built")
        self.assertEqual(run_protocol_case(None, scenario, forbidden), {"status": "adapter_not_provided"})
        self.assertEqual(run_protocol_case(Adapter(PIN, PIN, {}), scenario, forbidden), {"status": "unsupported"})

    def test_callback_and_handler_errors_are_infrastructure_errors(self):
        scenario = transfer_scenario(1, 1)
        def fail(_):
            raise ValueError("sample failure")
        key = (Operation.TRANSFER, Phase.PREPARE)
        for adapter, callback in ((Adapter(PIN, PIN, {key: lambda _: {}}), fail),
                                  (Adapter(PIN, PIN, {key: fail}), lambda _: {})):
            result = run_protocol_case(adapter, scenario, callback)
            self.assertEqual(result["status"], "infrastructure_error")
            self.assertEqual(result["error_type"], "ValueError")
            self.assertEqual(result["detail"], "sample failure")
