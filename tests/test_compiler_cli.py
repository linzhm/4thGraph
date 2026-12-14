"""Check the JSON entry points and fixed-plan boundaries."""

from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fourthgraph.benchmark.experiment import build_pinned_plan, digest, pin_candidate, run, select_candidates
from fourthgraph.bsv.engine import CONTEXT_PIN, VERIFIER_PIN, VERIFIER_VERSION, chain_metadata
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.script import asm
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.cli import main
from fourthgraph.compiler.api import REQUEST_SCHEMA as BUILD_REQUEST, BuildRequest, build


def invoke(args):
    out = StringIO()
    with redirect_stdout(out):
        code = main(args)
    return code, json.loads(out.getvalue())


class CompilerCliTests(unittest.TestCase):
    def test_json_and_cli_builds_share_the_same_frontend_and_defaults(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "locks.fth"
            (root / "local.fth").write_text(": inc ( cell -- cell ) 1+ ;\n")
            source.write_text("REQUIRE local.fth\n: lockme ( cell -- cell ) inc ;\n")
            request = root / "request.json"
            document = {"schema": BUILD_REQUEST, "source": source.name, "entry": "lockme",
                        "options": {"optimize": "safe"}}
            request.write_text(json.dumps(document))
            cli = invoke(["build", str(source), "--entry", "lockme", "--optimize", "safe"])
            self.assertEqual(cli, invoke(["build", "--request", str(request)]))
            with patch("sys.stdin", StringIO(json.dumps({**document, "source": str(source)}))):
                self.assertEqual(cli, invoke(["build", "--request", "-"]))
            self.assertEqual(cli[0], 0)
            self.assertEqual(cli[1]["libraries"][0]["name"], "local.fth")
            legacy = invoke([str(source), "--entry", "lockme", "--optimize", "safe"])[1]
            self.assertEqual(legacy["script_hex"], cli[1]["artifact"]["script_hex"])
            self.assertEqual(invoke(["build", "--request", str(request), "--entry", "another"])[0], 2)

    def test_groth16_link_rejects_request_before_reading_stdin(self):
        with patch("sys.stdin", Mock(wraps=StringIO(""))) as stdin:
            status, receipt = invoke(["build", "--request", "-", "--link-groth16", "link.json"])
        stdin.read.assert_not_called()
        self.assertEqual(status, 2)
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["diagnostic"], {
            "code": "invalid_request",
            "message": "--link-groth16 requires explicit source arguments",
        })

    def test_duplicate_keys_fail_in_build_requests_and_fixed_plans(self):
        with TemporaryDirectory() as temporary:
            plan = Path(temporary) / "plan.json"
            plan.write_text('{"requested": {"trace": false, "trace": false}}')
            with patch("sys.stdin", StringIO('{"source":"lock.fth","source":"lock.fth"}')):
                status, receipt = invoke(["inspect", "--request", "-"])
            self.assertEqual(status, 2)
            self.assertEqual(receipt["diagnostic"]["code"], "invalid_request")
            self.assertEqual(receipt["diagnostic"]["message"], "duplicate JSON key 'source'")
            status, receipt = invoke(["build", "--plan", str(plan)])
            self.assertEqual(status, 2)
            self.assertEqual(receipt["diagnostic"]["message"], "duplicate JSON key 'trace'")

    def test_wasm_name_stripping_rejects_non_boolean_options_and_other_kinds(self):
        request = {"schema": BUILD_REQUEST, "source": "main.fth"}
        for kind, value in (("wasm", 1), ("word", True), ("script-builder", True)):
            document = {**request, "kind": kind, "options": {"strip_wasm_names": value}}
            with self.subTest(kind=kind), patch("sys.stdin", StringIO(json.dumps(document))):
                status, receipt = invoke(["build", "--request", "-"])
                self.assertEqual(status, 2)
                self.assertEqual(receipt["diagnostic"]["code"], "invalid_request")
        with patch("sys.stdin", StringIO(json.dumps(request))) as source:
            status, receipt = invoke(["build", "--request", "-", "--strip-wasm-names"])
            self.assertEqual(status, 2)
            self.assertIn("options from the document", receipt["diagnostic"]["message"])
            self.assertEqual(source.tell(), 0)

    def test_experiment_rejects_duplicate_keys_in_objects_inside_arrays(self):
        source = StringIO('{"fixture":"square","plans":[{"passes":[],"passes":[]}]}')
        out = StringIO()
        with patch("sys.stdin", source), redirect_stdout(out), self.assertRaises(SystemExit) as error:
            main(["experiment", "run", "-"])
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(json.loads(out.getvalue())["diagnostic"], "duplicate JSON key 'passes'")

    def test_inspect_shows_a_missing_binding_with_source_location(self):
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / "param.fth"
            source.write_text("bytes-param: recipient 2 ;\n: configured ( -- bytes ) recipient ;\n")
            code, message = invoke(["inspect", str(source)])
            self.assertEqual(code, 2)
            self.assertEqual(message["diagnostic"]["code"], "missing_binding")
            self.assertEqual(message["diagnostic"]["parameter"], {"name": "recipient", "bytes": 2})
            self.assertEqual(message["diagnostic"]["source"]["line"], 1)
            code, report = invoke(["inspect", str(source), "--bind-bytes", "recipient=0102"])
            self.assertEqual(code, 0)
            self.assertEqual(report["bindings"], {"recipient": 2})

    def test_script_builder_remains_byte_exact(self):
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / "constructor.fth"
            source.write_text(": item ( -- script ) bsv-empty op-2 ;\n")
            result = build(BuildRequest(source, entry="item", kind="script-builder"))
            self.assertEqual(result["artifact"]["script_hex"], "52")

    def test_script_builder_compacts_only_the_selected_forth_fragment(self):
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / "fragments.fth"
            source.write_text('''
: fragment ( -- script ) bsv-empty bytes-hex abac7575 bsv-push op-drop op-drop bsv-compact-stack ;
: lock ( -- script ) bsv-empty op-codeseparator fragment bsv-cat-code op-checksig ;
: invalid ( -- script ) lock bsv-compact-stack ;
''')
            status, result = invoke(["build", str(source), "--kind", "script-builder", "--entry", "lock"])
            self.assertEqual(status, 0)
            self.assertEqual(result["artifact"]["script_hex"], "ab04abac75756dac")
            status, result = invoke(["build", str(source), "--kind", "script-builder", "--entry", "invalid"])
            self.assertEqual(status, 2)
            self.assertIn("signature or code separator", result["diagnostic"]["message"])

    def test_pin_rechecks_receipts_and_fixed_build_checks_the_artifact(self):
        report = run({"fixture": "square", "plans": [{"passes": ["stack"]}], "trace": True})
        candidate = report["ranking"][0]
        plan = pin_candidate(json.loads(json.dumps(report)), candidate)
        result = build_pinned_plan(plan)
        self.assertEqual(result["artifact"]["script_sha256"], plan["expected"]["sha256"])
        self.assertIn("target_stack_plan", result["trace"])
        plan["expected"]["sha256"] = "0" * 64
        plan["plan_sha256"] = digest({key: value for key, value in plan.items() if key != "plan_sha256"})
        with self.assertRaisesRegex(ValueError, "different Script bytes"):
            build_pinned_plan(plan)

    def test_canonical_ranking_does_not_depend_on_candidate_hashes(self):
        rows = [{"id": identifier, "applied": {"passes": [pass_], "rules": []},
                 "test": {"status": "passed"}, "artifact": {"bytes": 5},
                 "metrics": {"script_bytes": 5, "main_peak_items": 2, "alt_peak_items": 1, "compile_ns": 1}}
                for identifier, pass_ in (("a", "stack"), ("z", "share"))]
        report = select_candidates(rows, {}, spend=False, canonical=True)
        self.assertEqual(report["ranking"], ["z", "a"])


class OfflineSpendTests(unittest.TestCase):
    def setUp(self):
        self.parent = Transaction((Input(bytes(32), 0),), (Output(1000, asm("OP_1")),))
        self.spend = Transaction((Input(self.parent.txid_wire(), 0),), (Output(900, asm("OP_1")),))
        self.request = {"schema": REQUEST_SCHEMA, "transaction_hex": self.spend.serialize().hex(),
                        "parents": [self.parent.serialize().hex()], "utxo_heights": [3],
                        "spend_height": 4, "activation_height": 2}

    def test_wrong_parents_and_missing_heights_fail_before_engine_invocation(self):
        wrong = replace(self.parent, locktime=1).serialize().hex()
        with patch("fourthgraph.bsv.spend_validation.chain_metadata", side_effect=AssertionError("called engine")):
            for change in ({"parents": [wrong]}, {"utxo_heights": []}, {"utxo_heights": [5]},
                           {"utxo_heights": [True]}, {"transaction_hex": "aa"}):
                with self.subTest(change=change):
                    self.assertEqual(validate_spend({**self.request, **change})["status"], "request_error")

    def test_engine_mismatch_is_distinct_from_a_script_verdict(self):
        with patch("fourthgraph.bsv.spend_validation.chain_metadata", return_value={"version": "0.13.2", "commit": None}):
            with patch("sys.stdin", StringIO(json.dumps(self.request))):
                status, receipt = invoke(["validate-spend", "-"])
        self.assertEqual((status, receipt["status"]), (1, "engine_error"))

    def test_fixture_engine_selection_is_explicit_and_requires_both_pins(self):
        cases = [
            ([], VERIFIER_VERSION, VERIFIER_PIN),
            (["--verifier-fixture"], "0.13.2", CONTEXT_PIN),
            (["--verifier-fixture"], "0.13.2", VERIFIER_PIN),
            (["--verifier-fixture"], VERIFIER_VERSION, None),
        ]
        for flags, version, commit in cases:
            metadata = {"version": version, "commit": commit}
            with self.subTest(flags=flags, engine=metadata), patch(
                "fourthgraph.bsv.spend_validation.chain_metadata", return_value=metadata
            ), patch("sys.stdin", StringIO(json.dumps(self.request))):
                status, receipt = invoke(["validate-spend", *flags, "-"])
                self.assertEqual((status, receipt["status"]), (1, "engine_error"))
                self.assertEqual(receipt["engine"], {"name": "chain-gang", **metadata})

    def test_fixture_still_requires_a_matching_parent(self):
        request = {**self.request, "parents": []}
        with patch("sys.stdin", StringIO(json.dumps(request))):
            status, receipt = invoke(["validate-spend", "--verifier-fixture", "-"])
        self.assertEqual((status, receipt["status"]), (2, "request_error"))

    def test_engine_execution_errors_keep_their_diagnostics(self):
        errors = (ValueError("A provided data is not valid `utxo not found`"),
                  RuntimeError("Error evaluating the script `native call failed`"),
                  OSError("native library unavailable"))
        metadata = {"version": "0.13.2", "commit": CONTEXT_PIN}
        for error in errors:
            engine = SimpleNamespace(validate_at_heights=Mock(side_effect=error))
            with self.subTest(error=error), patch.dict("sys.modules", {"fourthgraph.bsv.chain_gang": engine}), \
                    patch("fourthgraph.bsv.spend_validation.chain_metadata", return_value=metadata):
                receipt = validate_spend(self.request)
                self.assertEqual((receipt["status"], receipt["diagnostic"]), ("engine_error", str(error)))

    def test_duplicate_spend_keys_are_request_errors(self):
        duplicate = json.dumps(self.request)[:-1] + ', "spend_height": 4}'
        with patch("sys.stdin", StringIO(duplicate)):
            status, receipt = invoke(["validate-spend", "-"])
        self.assertEqual((status, receipt["status"]), (2, "request_error"))
        self.assertEqual(receipt["diagnostic"], "duplicate JSON key 'spend_height'")

    def test_pinned_engine_distinguishes_valid_and_rejected_spends(self):
        try:
            metadata = chain_metadata()
        except ImportError:
            self.skipTest("pinned chain-gang is not installed")
        if metadata["commit"] != CONTEXT_PIN:
            self.skipTest("pinned chain-gang is not installed")

        overdrawn = replace(self.spend, outputs=(Output(1001, asm("OP_1")),))
        cases = ((self.spend, 0, "accepted", None), (overdrawn, 3, "rejected", "Output total exceeds input"))
        for spend, status, verdict, diagnostic in cases:
            request = {**self.request, "transaction_hex": spend.serialize().hex()}
            with self.subTest(verdict=verdict), patch("sys.stdin", StringIO(json.dumps(request))):
                code, receipt = invoke(["validate-spend", "-"])
                self.assertEqual((code, receipt["status"]), (status, verdict))
                self.assertEqual(receipt["engine"]["commit"], CONTEXT_PIN)
                if diagnostic:
                    self.assertIn(diagnostic, receipt["diagnostic"])
