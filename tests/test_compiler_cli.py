"""Check the JSON entry points and fixed-plan boundaries."""

from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.benchmark.experiment import build_pinned_plan, digest, pin_candidate, run, select_candidates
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
            request.write_text(json.dumps({"schema": BUILD_REQUEST, "source": "locks.fth", "entry": "lockme",
                                           "options": {"optimize": "safe"}}))
            cli = invoke(["build", str(source), "--entry", "lockme", "--optimize", "safe"])
            self.assertEqual(cli, invoke(["build", "--request", str(request)]))
            self.assertEqual(cli[0], 0)
            self.assertEqual(cli[1]["libraries"][0]["name"], "local.fth")
            legacy = invoke([str(source), "--entry", "lockme", "--optimize", "safe"])[1]
            self.assertEqual(legacy["script_hex"], cli[1]["artifact"]["script_hex"])
            self.assertEqual(invoke(["build", "--request", str(request), "--entry", "another"])[0], 2)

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
            self.assertEqual(validate_spend(self.request)["status"], "engine_error")
