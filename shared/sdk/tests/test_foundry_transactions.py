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


class FoundryScenarioRegressionTests(TestCase):
    def test_large_shape_uses_explicit_sponsor_budget(self):
        scenario = transfer_scenario(1, 101)
        with self.assertRaisesRegex(FixtureError, "sponsor"):
            freeze(scenario)
        candidate = freeze(scenario, sponsor_sats=2_000_000)
        self.assertEqual(len(candidate.sources), 1)
        self.assertEqual(len(candidate.destinations), 101)
        self.assertEqual(candidate.sponsor_sats, 2_000_000)
        self.assertEqual(measure(candidate)["sponsor_sats"], 2_000_000)
        source_sats = sum(source.parent.outputs[source.vout].value for source in candidate.sources)
        spent_sats = sum(output.value for output in candidate.transaction.outputs)
        self.assertEqual(candidate.sponsor_sats + source_sats - spent_sats, FEE_SATS)

    def test_participant_slots_stay_bound_and_are_order_independent(self):
        scenario = transfer_scenario(2, 2)
        first_input, second_input, first_output, second_output = scenario.contributions
        alice = Contribution("alice", first_input.sources, second_output.destinations)
        bob = Contribution("bob", second_input.sources, first_output.destinations)
        scenario = replace(scenario, contributions=(bob, alice))
        received = []
        adapter = Adapter(PIN, PIN, {(Operation.TRANSFER, Phase.PREPARE):
                                    lambda request: received.append(request) or {"status": "recorded"}})
        def project(shape):
            return {"shape": shape}
        result = run_protocol_case(adapter, scenario, project)
        self.assertEqual(result["status"], "result_returned")
        shape = received[-1]["shape"]
        self.assertEqual(shape.input_units, (6000, 6000))
        self.assertEqual(shape.output_units, (6000, 6000))
        self.assertEqual([(p.participant, p.input_slots, p.output_slots) for p in shape.participants],
                         [("alice", (0,), (1,)), ("bob", (1,), (0,))])
        self.assertFalse(hasattr(shape.participants[0], "parent"))
        reversed_scenario = replace(scenario, contributions=tuple(reversed(scenario.contributions)))
        self.assertEqual(run_protocol_case(adapter, reversed_scenario, project)["status"], "result_returned")
        self.assertEqual(received[-1]["shape"], shape)

    def test_invalid_shape_never_calls_request_builder_or_adapter(self):
        scenario = transfer_scenario(2, 1)
        first, second, output = scenario.contributions
        inputs = first.sources[0], second.sources[0]
        output_item = output.destinations[0]
        invalid_scenarios = {
            "empty participant": replace(scenario, contributions=(replace(first, participant=""), second, output)),
            "duplicate participant": replace(scenario, contributions=(first, replace(second, participant=first.participant), output)),
            "duplicate input slot": replace(scenario, contributions=(first, replace(second, sources=(replace(inputs[1], index=0),)), output)),
            "missing input slot": replace(scenario, contributions=(first, replace(second, sources=(replace(inputs[1], index=2),)), output)),
            "missing output slot": replace(scenario, contributions=(first, second, replace(output, destinations=(replace(output_item, index=1),)))),
            "zero units": replace(scenario, contributions=(replace(first, sources=(replace(inputs[0], units=0),)), second, output)),
            "fractional units": replace(scenario, contributions=(replace(first, sources=(replace(inputs[0], units=1.5),)), second, output)),
            "boolean units": replace(scenario, contributions=(replace(first, sources=(replace(inputs[0], units=True),)), second, output)),
            "unbalanced": replace(scenario, contributions=(first, second, replace(output, destinations=(replace(output_item, units=1),)))),
            "negative minted": replace(scenario, minted=-1),
        }
        def forbidden(_):
            self.fail("invalid shape must stop before callback or handler")
        adapter = Adapter(PIN, PIN, {(Operation.TRANSFER, Phase.PREPARE): forbidden})
        for label, invalid in invalid_scenarios.items():
            with self.subTest(label=label):
                with self.assertRaises(FixtureError):
                    freeze(invalid)
                result = run_protocol_case(adapter, invalid, forbidden)
                self.assertEqual(result["status"], "invalid_scenario")
