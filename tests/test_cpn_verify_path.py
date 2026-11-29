"""CLI-level path, evidence and independent Script replay checks."""
from copy import deepcopy
from contextlib import redirect_stdout
from io import StringIO
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.workflow.path_verify import PathError, _register_spent_outpoints, check, main

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "projects/workflow-examples/spv-path"
ARCHIVE = ROOT / "projects/workflow-examples/fixtures/spv-token-0c5e928-packets.json.xz"


def engine_available():
    try:
        return chain_metadata()["commit"] == CONTEXT_PIN
    except Exception:
        return False


class CPNVerifyPathTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="4thgraph-path-test-")
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        shutil.copytree(EXAMPLE / "forth", self.folder / "forth")
        self.spec = json.loads((EXAMPLE / "spec.json").read_text())
        self.candidate = json.loads((EXAMPLE / "candidate.json").read_text())

    def run_path(self, spec=None, candidate=None, *, mode="simulate", extra=(), archive=ARCHIVE):
        spec_path, candidate_path = self.folder / "spec.json", self.folder / "candidate.json"
        spec_path.write_text(json.dumps(self.spec if spec is None else spec))
        candidate_path.write_text(json.dumps(self.candidate if candidate is None else candidate))
        command = [sys.executable, "-m", "fourthgraph.workflow.protocol", "cpn", "verify-path",
                   str(spec_path), str(candidate_path), "--mode", mode, *extra]
        if archive is not None:
            command += ["--archive", str(archive)]
        result = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), capture_output=True, text=True)
        self.assertTrue(result.stdout, result.stderr)
        return result.returncode, json.loads(result.stdout)

    @unittest.skipUnless(engine_available(), "requires pinned chain-gang")
    def test_engine_failure_is_not_reported_as_script_rejection(self):
        cases = ((RuntimeError('adapter failed'), 'engine_error', 2),
                 (ValueError('Error evaluating the script `Top of stack is false`'), 'rejected', 1))
        for failure, expected, code in cases:
            with self.subTest(status=expected):
                out = StringIO()
                with patch('fourthgraph.bsv.chain_gang.validate_at_heights', side_effect=failure), redirect_stdout(out):
                    actual = main([str(EXAMPLE / 'spec.json'), str(EXAMPLE / 'candidate.json'),
                                   '--archive', str(ARCHIVE)])
                report = json.loads(out.getvalue())
                self.assertEqual(actual, code)
                self.assertEqual(report['status'], expected)
                self.assertFalse(report['verified'])

    def test_all_input_outpoints_are_registered_across_transactions(self):
        # Opaque labels represent all inputs, including inputs outside CPN ports.
        seen = set()
        _register_spent_outpoints(seen, iter((b"business-a:0", b"fee-a:0")))
        _register_spent_outpoints(seen, iter((b"business-a:1", b"fee-b:0")))
        self.assertEqual(len(seen), 4)
        with self.assertRaisesRegex(PathError, "across multiple transactions"):
            _register_spent_outpoints(seen, iter((b"business-b:0", b"fee-a:0")))
        self.assertNotIn(b"business-b:0", seen)
        with self.assertRaisesRegex(PathError, "transaction consumes a duplicate outpoint"):
            _register_spent_outpoints(set(), iter((b"same:0", b"same:0")))

    @unittest.skipUnless(engine_available(), "requires pinned chain-gang")
    def test_archived_replay_registers_every_input_not_just_cpn_ports(self):
        batches = []

        def capture(seen, outpoints):
            batch = list(outpoints)
            batches.append(batch)
            _register_spent_outpoints(seen, batch)

        with patch("fourthgraph.workflow.path_verify._register_spent_outpoints", side_effect=capture):
            result, code = check(EXAMPLE / "spec.json", EXAMPLE / "candidate.json", archive_path=ARCHIVE)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["script"]["status"], "passed")
        self.assertEqual([len(batch) for batch in batches], [4, 4])
        self.assertFalse(set(batches[0]) & set(batches[1]))

    @unittest.skipUnless(engine_available(), "requires pinned chain-gang")
    def test_archived_replay_rejects_unmapped_spends_of_graph_utxos(self):
        for step_index, place in ((0, "alice-300"), (1, "bob-received")):
            with self.subTest(place=place):
                spec, candidate = deepcopy(self.spec), deepcopy(self.candidate)
                transition = spec["graph"]["transitions"][step_index]
                step = candidate["steps"][step_index]
                transition["inputs"] = [arc for arc in transition["inputs"]
                                        if arc["name"] not in ("input_a", "opening_a")]
                del transition["metadata"]["input_vins"]["input_a"]
                del transition["metadata"]["evidence_for"]["opening_a"]
                spend = step["openings"].pop("opening_a")
                spec["requirements"]["targets"].append({"place": place, "outpoint": spend["outpoint"]})
                spec["joint_relations"] = []
                candidate["joint_results"] = []
                code, result = self.run_path(spec, candidate, mode="simulate")
                self.assertEqual(code, 0, result)
                self.assertTrue(result["path"]["reached"])
                code, result = self.run_path(spec, candidate, mode="scripts")
                self.assertEqual(code, 1, result)
                self.assertIn(f'undeclared spend of CPN outpoint {spend["outpoint"]}', result["reason"])

    def test_firing_respects_capacity_of_final_target_place(self):
        spec = deepcopy(self.spec)
        target = next(place for place in spec["graph"]["places"] if place["name"] == "carol-received")
        target["initial"] = 1
        target["metadata"]["outpoint"] = "11" * 32 + ":0"
        code, result = self.run_path(spec)
        self.assertEqual(code, 1, result)
        self.assertIn("t2 exceeds capacity of place carol-received", result["reason"])

    def test_firing_can_refill_a_place_it_consumes_from(self):
        spec = deepcopy(self.spec)
        first, second = spec["graph"]["transitions"]
        first["outputs"][0]["place"] = "alice-300"
        second["inputs"][0]["place"] = "alice-300"
        code, result = self.run_path(spec)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["path"]["reached"])

    def test_chronicle_height_is_required_for_scripts_and_validated_when_supplied(self):
        spec = deepcopy(self.spec)
        del spec["chronicle_activation_height"]
        code, result = self.run_path(spec, mode="simulate")
        self.assertEqual(code, 0, result)
        code, result = self.run_path(spec, mode="scripts")
        self.assertEqual(code, 1, result)
        self.assertIn("script replay requires chronicle_activation_height", result["reason"])

        for invalid in (None, True, "2", -1, 2**64):
            with self.subTest(height=invalid):
                spec["chronicle_activation_height"] = invalid
                code, result = self.run_path(spec, mode="scripts")
                self.assertEqual(code, 1, result)
                self.assertIn("chronicle_activation_height must be an unsigned 64-bit integer", result["reason"])

    @unittest.skipUnless(engine_available(), "requires pinned chain-gang")
    def test_replay_uses_author_declared_chronicle_height_for_each_transaction(self):
        from fourthgraph.bsv.chain_gang import validate_at_heights

        spec = deepcopy(self.spec)
        spec["chronicle_activation_height"] = 100
        spec_path = self.folder / "spec.json"
        spec_path.write_text(json.dumps(spec))
        with patch("fourthgraph.bsv.chain_gang.validate_at_heights", wraps=validate_at_heights) as validate:
            result, code = check(spec_path, EXAMPLE / "candidate.json", archive_path=ARCHIVE)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["script"]["chronicle_activation_height"], 100)
        self.assertEqual([call.kwargs["activation_height"] for call in validate.call_args_list], [100, 100])

    @unittest.skipUnless(engine_available(), "requires pinned chain-gang")
    def test_real_two_transfer_path_and_separate_parent_ports(self):
        code, result = self.run_path(mode="scripts")
        self.assertEqual(code, 0, result)
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["verified"])
        self.assertTrue(result["path"]["reached"])
        self.assertTrue(result["path"]["required_coverage"])
        self.assertFalse(result["path"]["all_graph_paths_checked"])
        self.assertEqual(result["script"]["status"], "passed")
        self.assertEqual(result["script"]["chronicle_activation_height"], 2)
        self.assertEqual(result["path"]["target_state"], "matched_archived_output")
        self.assertEqual(result["script"]["target_states"][0]["state"]["amount_sats"], 1000)
        self.assertEqual([row["inputs"] for row in result["script"]["transitions"]], [4, 4])
        parents = result["script"]["transitions"][1]["input_ports"]
        self.assertEqual([(row["port"], row["vin"], row["evidence_port"]) for row in parents],
                         [("input_a", 2, "opening_a"), ("input_b", 3, "opening_b")])
        self.assertEqual(parents[0]["outpoint"], "7c24c92c5d5f41c02ecd8a1479530b68c53e0405a6e3f596d25fc434d9a46184:0")
        self.assertEqual(parents[1]["outpoint"], "e064db2f57049494f1b9ad2ac378616bf979103a47b32eb7351769f4ffc833de:1")
        self.assertEqual(result["forth"]["status"], "references_only")
        self.assertFalse(result["forth"]["executed"])
        self.assertEqual(result["joint"]["status"], "simulated")
        self.assertFalse(result["joint"]["verified"])
        self.assertIn("current unspent status", result["not_checked"])

    def test_swapped_parent_evidence_or_cross_call_reuse_is_rejected(self):
        swapped = deepcopy(self.candidate)
        openings = swapped["steps"][1]["openings"]
        openings["opening_a"], openings["opening_b"] = openings["opening_b"], openings["opening_a"]
        code, result = self.run_path(candidate=swapped)
        self.assertEqual(code, 1)
        self.assertIn("evidence binding mismatch", result["reason"])

        reused = deepcopy(self.candidate)
        reused["steps"][1]["openings"]["opening_a"] = deepcopy(reused["steps"][0]["openings"]["opening_a"])
        code, result = self.run_path(candidate=reused)
        self.assertEqual(code, 1)
        self.assertIn("evidence binding mismatch", result["reason"])

    @unittest.skipUnless(engine_available(), "requires pinned chain-gang")
    def test_bound_parent_must_match_actual_vin_not_just_caller_claim(self):
        spec, candidate = deepcopy(self.spec), deepcopy(self.candidate)
        original = candidate["steps"][0]["openings"]["opening_a"]["outpoint"]
        fake = "11" * 32 + ":1"
        next(p for p in spec["graph"]["places"] if p["name"] == "alice-300")["metadata"]["outpoint"] = fake
        candidate["steps"][0]["openings"]["opening_a"]["outpoint"] = fake
        self.assertNotEqual(original, fake)
        code, result = self.run_path(spec, candidate, mode="scripts")
        self.assertEqual(code, 1)
        self.assertIn("actual prevout mismatch", result["reason"])

    def test_reachable_goal_without_required_transitions_is_not_coverage(self):
        spec = deepcopy(self.spec)
        shortcut = {"name": "shortcut", "word": "ORDINARY-TRANSFER-2X2?",
                    "inputs": [{"name": "in", "place": "alice-300", "type": "utxo-state"}],
                    "outputs": [{"name": "out", "place": "carol-received", "type": "utxo-state"}],
                    "metadata": {"domains": ["receiver"], "simulation_only": True, "evidence_for": {}}}
        spec["graph"]["transitions"].append(shortcut)
        target = spec["requirements"]["targets"][0]["outpoint"]
        path = {"schema_version": 1, "steps": [{"transition": "shortcut", "invocation": "shortcut-1",
                                                 "outputs": {"out": target}, "openings": {}}], "joint_results": []}
        code, result = self.run_path(spec, path)
        self.assertEqual(code, 1)
        self.assertTrue(result["path"]["reached"])
        self.assertFalse(result["path"]["required_coverage"])
        self.assertEqual(result["path"]["missing_required"], ["t1", "t2"])
        self.assertFalse(result["verified"])

    def test_joint_required_missing_simulated_and_unverifiable(self):
        spec = deepcopy(self.spec)
        spec["joint_relations"][0]["required"] = True
        missing = deepcopy(self.candidate)
        missing["joint_results"] = []
        code, result = self.run_path(spec, missing)
        self.assertEqual(code, 1)
        self.assertEqual(result["joint"]["status"], "missing")
        self.assertFalse(result["verified"])
        code, result = self.run_path(spec)
        self.assertEqual(code, 1)
        self.assertIn("simulated, not verified", result["reason"])
        code, result = self.run_path(spec, extra=("--simulate-joint",))
        self.assertEqual(code, 2)
        self.assertEqual(result["status"], "simulation_only")
        self.assertFalse(result["joint"]["verified"])
        self.assertFalse(result["verified"])
        claimed = deepcopy(self.candidate)
        claimed["joint_results"][0]["status"] = "verified"
        code, result = self.run_path(spec, claimed)
        self.assertEqual(code, 1)
        self.assertIn("no joint verification backend", result["reason"])

    def test_joint_wrong_domain_cross_call_or_wrong_output_rejected(self):
        for mutation in ("domain", "invocation", "output"):
            candidate = deepcopy(self.candidate)
            result = candidate["joint_results"][0]
            if mutation == "domain":
                result["rules"][0]["domain"] = "receiver"
            elif mutation == "invocation":
                result["invocation"] = "alice-to-bob"
            else:
                result["outputs"]["result"]["outpoint"] = candidate["steps"][0]["outputs"]["output_a"]
            with self.subTest(mutation=mutation):
                code, output = self.run_path(candidate=candidate)
                self.assertEqual(code, 1)
                self.assertFalse(output["verified"])

    def test_source_identity_and_approved_spec_digest_are_checked(self):
        approved = sha256(json.dumps(self.spec).encode()).hexdigest()
        code, result = self.run_path(extra=("--spec-sha256", approved))
        self.assertEqual(code, 0, result)
        self.assertEqual(result["spec_sha256"], approved)
        code, result = self.run_path(extra=("--spec-sha256", "00" * 32))
        self.assertEqual(code, 1)
        self.assertIn("approved identity", result["reason"])
        (self.folder / "forth/validate.fth").write_text(": OTHER ( -- ) ;\n")
        code, result = self.run_path()
        self.assertEqual(code, 1)
        self.assertIn("Forth source digest mismatch", result["reason"])

    def test_simulated_private_joint_references_are_not_proofs(self):
        candidate = deepcopy(self.candidate)
        candidate["joint_results"][0]["inputs"]["approval_share"]["domain"] = "payer"
        code, result = self.run_path(candidate=candidate)
        self.assertEqual(code, 1)
        self.assertIn("input domain mismatch", result["reason"])
        candidate = deepcopy(self.candidate)
        candidate["joint_results"][0]["inputs"]["approval_share"]["reference_sha256"] = "not-a-hash"
        code, result = self.run_path(candidate=candidate)
        self.assertEqual(code, 1)
        spec, candidate = deepcopy(self.spec), deepcopy(self.candidate)
        spec["joint_relations"][0]["outputs"][0]["visibility"] = "private"
        output = candidate["joint_results"][0]["outputs"]["result"]
        del output["value_hex"]
        output["value_sha256"] = sha256(b"simulated private result").hexdigest()
        code, result = self.run_path(spec, candidate)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["joint"]["calls"][0]["privacy"], "declared, not verified")
        self.assertFalse(result["joint"]["verified"])

    def test_required_parent_evidence_ports_and_unique_resource(self):
        spec = deepcopy(self.spec)
        t2 = spec["graph"]["transitions"][1]
        t2["inputs"] = [port for port in t2["inputs"] if port["name"] != "opening_b"]
        del t2["metadata"]["evidence_for"]["opening_b"]
        code, result = self.run_path(spec)
        self.assertEqual(code, 1)
        self.assertIn("one evidence port per UTXO", result["reason"])
        spec = deepcopy(self.spec)
        a, b = spec["graph"]["places"][:2]
        b["metadata"]["outpoint"] = a["metadata"]["outpoint"]
        code, result = self.run_path(spec)
        self.assertEqual(code, 1)
        self.assertIn("duplicate initial UTXO", result["reason"])

    @unittest.skipUnless(engine_available(), "requires pinned chain-gang")
    def test_archive_identity_is_required(self):
        altered = self.folder / "altered.xz"
        altered.write_bytes(ARCHIVE.read_bytes() + b"x")
        code, result = self.run_path(mode="scripts", archive=altered)
        self.assertEqual(code, 1)
        self.assertIn("archive digest", result["reason"])

    @unittest.skipUnless(engine_available(), "requires pinned chain-gang")
    def test_target_state_is_checked_against_actual_archived_output(self):
        for field, wrong in (("amount_sats", 999), ("lock_sha256", "00" * 32)):
            spec = deepcopy(self.spec)
            spec["requirements"]["targets"][0]["state"][field] = wrong
            with self.subTest(field=field):
                code, result = self.run_path(spec, mode="scripts")
                self.assertEqual(code, 1)
                self.assertIn("target state differs", result["reason"])
        spec = deepcopy(self.spec)
        spec["requirements"]["targets"][0]["state"]["amount_sats"] = 999
        code, result = self.run_path(spec, mode="simulate")
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "simulation_only")
        self.assertEqual(result["path"]["target_state"], "declared_not_checked")
        self.assertFalse(result["verified"])
        # Application-specific semantic claims are never silently accepted.
        spec = deepcopy(self.spec)
        spec["requirements"]["targets"][0]["state"]["units"] = 350
        code, result = self.run_path(spec, mode="simulate")
        self.assertEqual(code, 1)
        self.assertFalse(result["verified"])
        self.assertIn("expected object", result["reason"])


if __name__ == "__main__":
    unittest.main()
