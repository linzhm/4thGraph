"""Regression cases for joint proof and transaction planning."""

from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import json
import os
import re
import subprocess
import sys
import unittest
from unittest.mock import patch

from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.transaction import Output, Transaction
from fourthgraph.compiler.source import CompileError, SourceCompiler
from fourthgraph.replay.cpn_receipt import _check_scripts
from fourthgraph.replay.workflow import TestKeys
from fourthgraph.reporting import output_matches, transaction_from_record
from fourthgraph.verification.circuit_backend import emit_stage_circuit
from fourthgraph.verification.lineage import lineage_statement
from fourthgraph.workflow.cpn_workbench import carried_state, export_designer, export_workbench
from fourthgraph.workflow.proof_planner import compile_evidence_plans, evidence_path, rebuild_candidate
from fourthgraph.workflow.workflow_contract import state_fields

SOURCE = Path(__file__).resolve().parents[1] / "projects/proof-counter/workflow.fth"


class ReceiptScriptTests(unittest.TestCase):
    def test_negative_control_requires_a_script_rejection(self):
        tx = Transaction((), ())
        with patch("fourthgraph.replay.cpn_receipt.validate_at_heights") as validate:
            validate.side_effect = ValueError("Error evaluating the script `OP_VERIFY failed`")
            self.assertEqual(_check_scripts(tx, [], {}, expected=False), str(validate.side_effect))
            with self.assertRaisesRegex(ValueError, "chain-gang rejected"):
                _check_scripts(tx, [], {}, expected=True)
            for error in (RuntimeError("engine unavailable"), ValueError("invalid context")):
                with self.subTest(error=error):
                    validate.side_effect = error
                    with self.assertRaisesRegex(ValueError, "chain-gang verification failed"):
                        _check_scripts(tx, [], {}, expected=False)
            validate.side_effect = None
            with self.assertRaisesRegex(ValueError, "chain-gang accepted control"):
                _check_scripts(tx, [], {}, expected=False)


class SyntheticReplayTests(unittest.TestCase):
    def test_counter_demo_replays_both_carriers_and_the_policy_control(self):
        if chain_metadata()["commit"] != CONTEXT_PIN:
            self.skipTest("requires the pinned chain-gang build")
        root = SOURCE.parents[2]
        with TemporaryDirectory() as directory:
            out = Path(directory)
            result = subprocess.run(["bash", "tools/cpn_demo.sh", "--synthetic", directory], cwd=root,
                                    env={**os.environ, "CPN_PYTHON": sys.executable},
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)

            def read(name):
                return json.loads((out / f"{name}.json").read_bytes())

            direct, handoff, atomic = (read(f"{name}-receipt") for name in ("direct", "handoff", "atomic-direct"))
            self.assertEqual((out / "workflow.fth").read_bytes(), SOURCE.read_bytes())
            for name, receipt in zip(("direct", "handoff", "atomic-direct"), (direct, handoff, atomic), strict=True):
                self.assertEqual(receipt["evidence_scope"], "synthetic")
                verified = read(f"{name}-verified")
                self.assertEqual(verified["bsv_node"], "not run")
                self.assertEqual(verified["controls"], {"reordered_outputs": "rejected"})
                terminal = transaction_from_record(receipt["spends"][-1], node_observed=False)
                self.assertTrue(output_matches(terminal.outputs[0], receipt["build"]["terminal_outputs"]["settle"]))
                self.assertEqual(carried_state(terminal.outputs[1], "receipt", "", receipt["build"])["state_u32"], 20)

            (advance, decide) = handoff["spends"]
            state_tx = transaction_from_record(advance, node_observed=False)
            self.assertEqual(decide["previous"], [f"{state_tx.txid()}:0"])
            self.assertEqual(carried_state(state_tx.outputs[0], "state", "advance", handoff["build"])["state_u32"], 20)
            self.assertEqual([row["step"] for row in direct["spends"]], ["fused"])
            for field in ("plan_sha256", "transaction_graph", "word_builds"):
                self.assertEqual(direct["build"][field], atomic["build"][field])
            self.assertNotEqual(direct["build"]["artifact_sha256"], atomic["build"]["artifact_sha256"])
            self.assertEqual(direct["spends"][0]["raw"], atomic["spends"][0]["raw"])
            excluded = atomic["build"]["schedule_explanation"]["candidates"]["path/handoff"]
            self.assertFalse(excluded["eligible"])
            self.assertEqual(excluded["exclusions"][0]["code"], "atomicity_required")

    def test_fixed_start_demo_checks_both_replayed_states_before_comparing_bytes(self):
        if chain_metadata()["commit"] != CONTEXT_PIN:
            self.skipTest("requires the pinned chain-gang build")
        root = SOURCE.parents[2]
        env = {**os.environ, "CPN_PYTHON": sys.executable, "PYTHONPATH": str(root / "src")}
        with TemporaryDirectory() as directory:
            out = Path(directory)

            def run(*command):
                return subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, timeout=30)

            result = run("bash", "tools/cpn_demo.sh", "--fixed-start", directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            comparison = json.loads((out / "comparison.json").read_bytes())
            self.assertEqual(comparison["status"], "comparable")
            left, right = comparison["baseline"], comparison["candidate"]
            self.assertEqual(left["start_id"], comparison["expected_start_id"])
            self.assertEqual(left["start_id"], right["start_id"])
            self.assertEqual(left["start"], json.loads((out / "starting-fixture.json").read_bytes()))
            self.assertEqual(right["transaction_order"], ["deploy", "advance", "decide"])
            self.assertEqual(comparison["measured_path_delta_bytes"],
                             right["measured_path_bytes"] - left["measured_path_bytes"])

            def compare(other, fixture=out / "starting-fixture.json"):
                result = run(sys.executable, "-m", "fourthgraph.workflow.protocol", "cpn", "verify",
                             str(out / "direct-receipt.json"), "--report", str(out / "report.json"),
                             "--compare-start", str(other),
                             "--starting-fixture", str(fixture))
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["status"], "not_comparable")
                self.assertNotIn("measured_path_delta_bytes", report)
                return report

            # The same transactions still validate after this post-activation height shift.
            # Their starting rule contexts differ despite the identical prevout bytes.
            handoff = json.loads((out / "handoff-receipt.json").read_bytes())
            handoff["bootstrap"]["height"] += 1
            for row in (handoff["deployment"], *handoff["spends"], *handoff["rejections"].values()):
                context = row["validation_context"]
                context["spend_height"] += 1
                context["utxo_heights"] = [height + 1 for height in context["utxo_heights"]]
            shifted = out / "shifted-context.json"
            shifted.write_text(json.dumps(handoff))
            shifted_report = compare(shifted)
            self.assertEqual(shifted_report["reasons"], ["starting_state_mismatch", "starting_fixture_mismatch"])
            shifted_fixture = out / "shifted-starting-fixture.json"
            shifted_fixture.write_text(json.dumps(shifted_report["candidate"]["start"]))
            self.assertEqual(compare(out / "handoff-receipt.json", shifted_fixture)["reasons"],
                             ["starting_fixture_mismatch"])
            self.assertEqual(compare(out / "atomic-direct-receipt.json")["reasons"], ["workload_or_policy_mismatch"])
            self.check_decision_views(run, out, shifted)

            modified = left["start"]
            modified["ordered_utxos"][0]["satoshis"] += 1
            wrong_fixture = out / "wrong-amount.json"
            wrong_fixture.write_text(json.dumps(modified))
            malformed = run(sys.executable, "-m", "fourthgraph.workflow.protocol", "cpn", "verify",
                            str(out / "direct-receipt.json"), "--report", str(out / "report.json"),
                            "--compare-start", str(out / "handoff-receipt.json"),
                            "--starting-fixture", str(wrong_fixture))
            self.assertNotEqual(malformed.returncode, 0)
            self.assertIn("starting fixture inputs do not match their serialized parent outputs", malformed.stderr)
            self.assertFalse(malformed.stdout)
            result = run(sys.executable, "-m", "fourthgraph.workflow.protocol", "cpn", "replay",
                         str(out / "workflow.fth"), "--report", str(out / "report.json"),
                         "--backend-catalog", str(out / "catalog.json"), "--candidate", "path/direct",
                         "--synthetic", "--starting-fixture", str(wrong_fixture), "--output", str(out / "invalid.json"))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("starting fixture inputs do not match their serialized parent outputs", result.stderr)
            self.assertFalse((out / "invalid.json").exists())

    def check_decision_views(self, run, out, shifted):
        def read(directory):
            report = json.loads((directory / "decision-report.json").read_bytes())
            markdown = (directory / "decision-report.md").read_text()
            return report, {row["candidate"]: row for row in report["rows"]}, markdown

        decision, rows, markdown = read(out / "decision")
        self.assertEqual(decision["ranked_by_path_bytes"], ["path/direct", "path/handoff"])
        handoff = rows["path/handoff"]
        self.assertEqual(handoff["start_id"], decision["starting_fixture"]["start_id"])
        self.assertEqual(handoff["comparison_status"], "comparable")
        self.assertEqual(handoff["measured_path_delta_bytes"], 2953)
        self.assertEqual(handoff["stage_delta_bytes"]["deploy"]["transaction"], 755)
        self.assertIsNone(handoff["stage_delta_bytes"]["advance"]["transaction"])
        self.assertIn("[CPN plan](../report.json)", markdown)
        self.assertIn("[`path/handoff`](../handoff-receipt.json)", markdown)
        self.assertIn("verified / synthetic | comparable | reordered_outputs rejected | 4352 (+2953)", markdown)

        atomic, rows, markdown = read(out / "atomic-decision")
        self.assertEqual(atomic["ranked_by_path_bytes"], ["path/direct"])
        handoff = rows["path/handoff"]
        self.assertFalse(handoff["eligible"])
        self.assertEqual(handoff["replay_status"], "not_run")
        self.assertEqual([row["code"] for row in handoff["exclusions"]], ["atomicity_required"])
        self.assertIsNone(handoff["measured_path_bytes"])
        self.assertIn("`path/handoff` | excluded (`atomicity_required`) | not_run | not_run | N/A | N/A", markdown)

        def regenerate(directory, handoff_receipt=None, *, baseline_receipt=out / "direct-receipt.json"):
            args = [sys.executable, "-m", "fourthgraph.reporting", str(out / "report.json"),
                    "--output-dir", str(directory), "--starting-fixture", str(out / "starting-fixture.json"),
                    "--cpn-baseline", "path/direct", "--candidate", "path/handoff", "--receipt", "path/direct",
                    str(baseline_receipt)]
            if handoff_receipt is not None:
                args.extend(["--receipt", "path/handoff", str(handoff_receipt)])
            process = run(*args)
            self.assertEqual(process.returncode, 0, process.stderr)
            return read(directory)

        regenerated = out / "regenerated"
        regenerate(regenerated, out / "handoff-receipt.json")
        for filename in ("decision-report.json", "decision-report.md"):
            self.assertEqual((regenerated / filename).read_bytes(), (out / "decision" / filename).read_bytes())

        cases = [
            ("shifted", shifted, "verified", "not_comparable", "starting_state_mismatch"),
            ("foreign", out / "direct-receipt.json", "replay_error", "not_run", "replay_error"),
            ("absent", None, "not_run", "not_run", "not_run"),
        ]
        for label, receipt, replay_status, comparison_status, text in cases:
            with self.subTest(label=label):
                report, rows, markdown = regenerate(out / label, receipt)
                handoff = rows["path/handoff"]
                self.assertTrue(handoff["eligible"])
                self.assertEqual(handoff["replay_status"], replay_status)
                self.assertEqual(handoff["comparison_status"], comparison_status)
                self.assertIsNone(report["ranked_by_path_bytes"])
                self.assertIsNone(handoff["measured_path_delta_bytes"])
                self.assertIn(text, markdown)
        report, rows, markdown = regenerate(out / "wrong-policy", out / "handoff-receipt.json",
                                            baseline_receipt=out / "atomic-direct-receipt.json")
        self.assertEqual(rows["path/direct"]["replay_status"], "replay_error")
        self.assertIn("original candidate report", rows["path/direct"]["error"])
        self.assertEqual(rows["path/handoff"]["comparison_reasons"], ["baseline_replay_unavailable"])
        self.assertIsNone(report["ranked_by_path_bytes"])
        self.assertIn("baseline_replay_unavailable", markdown)


class WorkflowEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.keys = TestKeys().public
        self.options = dict(mode="auto", target="both", optimization="stack", objective="path-bytes",
                            available_authorizers=None, sighash_family="bip143")

    def compile(self, directives, **kwargs):
        source = SourceCompiler(SOURCE.read_text() + "\n" + directives, source_path=SOURCE)
        return source, compile_evidence_plans(source, self.keys, 19, self.directory, **self.options, **kwargs)

    def test_atomic_policy_and_exact_rebuild(self):
        source, (contract, artifact) = self.compile("atomic: advance decide ;")
        report = artifact["schedule_explanation"]
        self.assertIsNotNone(contract)
        self.assertEqual(report["selected"], "fused/script")
        self.assertIn("atomicity_required", [reason["code"] for reason in
                                            report["candidates"]["serial/script"]["exclusions"]])
        self.assertIn("missing_setup", [reason["code"] for reason in
                                       report["candidates"]["fused/groth16-bls12-381"]["exclusions"]])
        round_trip = json.loads(json.dumps(artifact))
        _, rebuilt = rebuild_candidate(source, round_trip, "atomic/script", self.directory, None)
        self.assertEqual(rebuilt["plan_sha256"], report["candidates"]["atomic/script"]["plan_sha256"])
        round_trip["schedule_explanation"]["imports"]["counter.fth"] = "different"
        with self.assertRaisesRegex(CompileError, "import digests changed"):
            rebuild_candidate(source, round_trip, "atomic/script", self.directory, None)

    def test_private_stage_fails_closed_with_no_setup(self):
        path = SOURCE.with_name("workflow-private.fth")
        source = SourceCompiler(path.read_text(), source_path=path)
        contract, report = compile_evidence_plans(source, self.keys, 19, self.directory, **self.options)
        self.assertIsNone(contract)
        self.assertIsNone(report["selected"])
        for backend in ("script", "r1cs"):
            codes = [row["code"] for row in report["candidates"][f"fused/{backend}"]["exclusions"]]
            self.assertIn("private_witness_disclosure", codes)
        circuit, public = emit_stage_circuit(source.workflow().stages[-1])
        self.assertEqual(public, ("route", "state", "bindLo", "bindHi"))
        self.assertIn(b"signal input witness0", circuit)
        self.assertNotIn(b"public [state, bindLo, bindHi, witness0]", circuit)

    def test_profile_tuning_pins_the_exact_variant_and_compares_one_source(self):
        source, (_, artifact) = self.compile("", optimizations=("baseline", "safe", "stack"))
        report = artifact["schedule_explanation"]
        candidates = report["candidates"]
        self.assertEqual(report["ranked_candidates"][0], report["selected"])
        self.assertEqual(artifact["optimization"], candidates[report["selected"]]["optimization"])
        for profile in ("baseline", "safe", "stack"):
            name = f"fused/script~{profile}"
            self.assertTrue(candidates[name]["eligible"])
            self.assertEqual(candidates[name]["optimization"], profile)
            _, rebuilt = rebuild_candidate(source, json.loads(json.dumps(artifact)), name, self.directory, None)
            self.assertEqual(rebuilt["optimization"], profile)
            self.assertEqual(rebuilt["plan_sha256"], candidates[name]["plan_sha256"])
        with self.assertRaisesRegex(CompileError, "distinct compiler optimizations"):
            self.compile("", optimizations=("stack", "stack"))

    def test_recursive_edge_resolves_wire_slots_and_preserves_issuance(self):
        source = """
: tx-edge ( transaction -- outpoint outpoint )
    dup #0 tx-input-prevout swap #1 tx-output-outpoint ;
recursive: lineage tx-edge ;
"""
        statement = lineage_statement(SourceCompiler(source), "lineage")
        self.assertEqual((statement["input_slot"], statement["output_slot"]), (0, 1))
        self.assertIn("same_issuance", statement["step"])
        self.assertIn("valid_predecessor_proof", statement["step"])
        reverse = source.replace("tx-output-outpoint ;", "tx-output-outpoint swap ;")
        with self.assertRaisesRegex(CompileError, "consumed outpoint before"):
            lineage_statement(SourceCompiler(reverse), "lineage")
        _, (contract, report) = self.compile(source)
        self.assertIsNone(contract)
        self.assertEqual(report["recursive_statements"], [statement])
        self.assertIn("recursive_backend_unavailable", [row["code"] for row in
                      report["candidates"]["fused/script"]["exclusions"]])

    def test_workbench_embeds_original_report_and_canonical_plan_as_data(self):
        _, (_, artifact) = self.compile("")
        report, output = self.directory / "report.json", self.directory / "workbench.html"
        report.write_text(json.dumps(artifact))
        title = "</script><tag>"
        export_workbench(report, [], output=output, title=title)
        html = output.read_text()
        self.assertNotIn(title, html)
        (embedded,) = re.findall(r'<script id="workbench-data" type="application/json">(.*?)</script>', html)
        payload = json.loads(embedded)
        self.assertEqual(payload["title"], title)
        self.assertEqual(payload["report"], json.loads(report.read_bytes()))
        plan = payload["packages"][payload["selected"]]["plan"]
        self.assertEqual(sha256(plan.encode()).hexdigest(), artifact["plan_sha256"])
        with self.assertRaisesRegex(ValueError, "unknown candidate"):
            export_workbench(report, [], output=output, title=title, selected="unreported")

    def test_workbench_decodes_only_the_declared_state_carrier(self):
        root = bytes(range(32))
        state = state_fields(root, 20)
        build = {"state_output": {"satoshis": 100, "script_suffix_hex": "51"},
                 "receipt": {"satoshis": 0, "script_prefix_hex": "006a"}}
        expected = {"state_u32": 20, "root_txid": root[::-1].hex()}
        self.assertEqual(carried_state(Output(100, state + b"\x51"), "state", "advance", build), expected)
        self.assertEqual(carried_state(Output(0, b"\x00\x6a" + state), "receipt", "decide", build), expected)
        self.assertEqual(carried_state(Output(100, state + b"\x52"), "state", "advance", build), {})

    def test_standalone_designer_embeds_no_fake_report(self):
        output = self.directory / "draft.html"
        export_designer(output=output, title="CPN draft")
        (data,) = re.findall(r'<script id="workbench-data" type="application/json">(.*?)</script>', output.read_text())
        model = json.loads(data)
        self.assertTrue(model["editor_start"])
        self.assertEqual(model["candidates"], [])
        self.assertIsNone(model["report"])

    def test_composition_checks_statement_flow_and_refuses_unlinked_paths(self):
        path = {
            "stage": "decide", "terminal": "snark",
            "nodes": {
                "snark": {"backend": "groth16-bls12-381", "proves": "decide", "requires": {"stark": "edge"}},
                "stark": {"backend": "winterfell-sha256", "proves": "edge", "requires": {}},
            },
        }
        config = self.directory / "catalog.json"
        config.write_text(json.dumps({"evidence_paths": {"wrap": path}}))
        _, (_, artifact) = self.compile("", catalog=config)
        row = artifact["schedule_explanation"]["candidates"]["evidence/wrap"]
        self.assertEqual([item["id"] for item in row["evidence_graph"]["nodes"]], ["stark", "snark"])
        self.assertFalse(row["eligible"])
        path["nodes"]["stark"]["requires"] = {"snark": "decide"}
        with self.assertRaisesRegex(ValueError, "cycle"):
            evidence_path("wrap", path, {"decide"})
        path["nodes"]["stark"]["requires"] = {}
        path["nodes"]["snark"]["requires"] = {"stark": "different-edge"}
        with self.assertRaisesRegex(ValueError, "statement mismatch"):
            evidence_path("wrap", path, {"decide"})

    def test_named_workflow_paths_keep_roles_and_rebuild_only_the_same_allocation(self):
        config = self.directory / "catalog.json"
        roles = {stage: {"role": role, "backend": backend} for stage, role, backend in (
            ("advance", "advance state", "script"), ("decide", "choose settlement", "script"),
        )}
        paths = {"combined": {"layout": "atomic", "stages": roles},
                 "fused": {"layout": "fused", "stages": roles},
                 "separate": {"layout": "serial", "stages": roles},
                 "stark": {"layout": "atomic", "stages": {
                     **roles, "advance": {"role": "prove the trace", "backend": "winterfell-sha256"},
                 }}}
        config.write_text(json.dumps({"workflow_paths": paths}))
        source, (_, artifact) = self.compile("atomic: advance decide ;", catalog=config)
        rows = artifact["schedule_explanation"]["candidates"]
        self.assertEqual(rows["path/combined"]["plan_sha256"], rows["atomic/script"]["plan_sha256"])
        self.assertEqual(rows["path/combined"]["stage_roles"][0]["role"], "advance state")
        self.assertEqual(rows["path/fused"]["plan_sha256"], rows["fused/script"]["plan_sha256"])
        self.assertFalse(rows["path/separate"]["eligible"])
        self.assertEqual(rows["path/stark"]["exclusions"][0]["code"], "workflow_path_unavailable")
        _, rebuilt = rebuild_candidate(source, artifact, "path/combined", self.directory, config)
        self.assertEqual(rebuilt["plan_sha256"], rows["path/combined"]["plan_sha256"])
        roles["decide"]["role"] = "different allocation"
        config.write_text(json.dumps({"workflow_paths": paths}))
        with self.assertRaisesRegex(CompileError, "candidate artifacts changed"):
            rebuild_candidate(source, artifact, "path/combined", self.directory, config)


if __name__ == "__main__":
    unittest.main()
