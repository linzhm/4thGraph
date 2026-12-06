"""Regression checks for the reusable compiler comparison report."""

from contextlib import redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.benchmark.compare import REQUEST_SCHEMA, SCHEMA, _spend_deltas
from fourthgraph.cli import main
from fourthgraph.compiler.api import REQUEST_SCHEMA as BUILD_REQUEST
from fourthgraph.compiler.comparison import build_artifacts, compare_artifacts


_PADDING = "4c" * 64
_VECTOR_SOURCE = """REQUIRE BSV
bytes-param: padding 64 ;
bytes-param: compact-mode 1 ;
: lock ( -- script )
    bsv-empty op-size op-1 op-lessthanorequal op-verify
    padding compact-mode byte>cell if bsv-push-constant else bsv-push then ;
"""


def _vector_request(root, *, candidate_padding=_PADDING):
    (root / "lock.fth").write_text(_VECTOR_SOURCE, encoding="utf-8")
    variants = {}
    for name, padding, mode in (("literal", _PADDING, "00"), ("compact", candidate_padding, "01")):
        build = root / f"{name}.json"
        build.write_text(json.dumps({
            "schema": BUILD_REQUEST, "kind": "script-builder", "source": "lock.fth", "entry": "lock",
            "bindings": {"padding": padding, "compact-mode": mode},
        }), encoding="utf-8")
        variants[name] = {"build": build.name}
    return {
        "schema": REQUEST_SCHEMA, "baseline": "literal", "variants": variants,
        "script_test": {"vectors": [
            {"id": "empty-item", "inputs_hex": [""], "outputs_hex": ["", _PADDING]},
            {"id": "zero-byte", "inputs_hex": ["00"], "outputs_hex": ["00", _PADDING]},
            {"id": "oversized-item", "inputs_hex": ["0000"], "outputs_hex": ["0000", _PADDING],
             "expect": "rejected"},
        ]},
    }


def _run_request(root, request):
    path = root / "comparison.json"
    path.write_text(json.dumps(request), encoding="utf-8")
    output = StringIO()
    with redirect_stdout(output):
        status = main(["compare", str(path)])
    return status, json.loads(output.getvalue())


class ComparisonTests(unittest.TestCase):
    def test_cli_builds_multiple_relative_requests_and_compares_exact_bytes(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            variants = {}
            for name, script in (("original", "op-2"), ("same-size", "op-3"), ("larger", "op-2 op-dup")):
                directory = root / name
                directory.mkdir()
                (directory / "lock.fth").write_text(f": lock ( -- script ) bsv-empty {script} ;\n")
                (directory / "build.json").write_text(json.dumps({
                    "schema": BUILD_REQUEST, "kind": "script-builder", "source": "lock.fth", "entry": "lock",
                }))
                variants[name] = {"build": f"{name}/build.json"}
            request = root / "comparison.json"
            request.write_text(json.dumps({"schema": REQUEST_SCHEMA, "baseline": "original", "variants": variants}))
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["compare", str(request)]), 0)
            report = json.loads(output.getvalue())

        self.assertEqual(report["schema"], SCHEMA)
        self.assertEqual(report["status"], "passed")
        self.assertNotIn("spend", report)
        same_size = report["comparisons"]["same-size"]["artifacts"]["script"]
        self.assertEqual((same_size["status"], same_size["delta_bytes"]), ("changed", 0))
        self.assertNotEqual(same_size["baseline"]["sha256"], same_size["candidate"]["sha256"])
        self.assertEqual(report["comparisons"]["larger"]["artifacts"]["script"]["delta_bytes"], 1)

    def test_comparison_failure_is_json_with_nonzero_exit(self):
        with TemporaryDirectory() as temporary:
            request = Path(temporary) / "comparison.json"
            request.write_text(json.dumps({"schema": REQUEST_SCHEMA, "baseline": "absent", "variants": {}}))
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["compare", str(request)]), 2)
        report = json.loads(output.getvalue())
        self.assertEqual((report["schema"], report["status"]), (SCHEMA, "failed"))

    @unittest.skipUnless(find_spec("tx_engine"), "requires chain-gang")
    def test_cli_script_vectors_verify_smaller_same_source_build(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = _vector_request(root)
            engines = ["chain_gang"]
            if os.environ.get("REGTEST_COOKIE"):
                engines.append("bsv_node")
                request["script_test"]["engines"] = engines
            code, report = _run_request(root, request)

        self.assertEqual(code, 0, report)
        self.assertEqual((report["schema"], report["status"]), (SCHEMA, "passed"))
        self.assertEqual(report["script_test"]["engines"], engines)
        self.assertEqual(report["script_test"]["vector_count"], 3)
        self.assertRegex(report["script_test"]["vectors_sha256"], r"^[0-9a-f]{64}$")
        self.assertLess(report["comparisons"]["compact"]["artifacts"]["script"]["delta_bytes"], 0)
        for name in ("literal", "compact"):
            outcome = report["variants"][name]["script_test"]
            self.assertEqual(outcome["status"], "passed")
            self.assertEqual(set(outcome["cases"]), {"empty-item", "zero-byte", "oversized-item"})
            for vector in request["script_test"]["vectors"]:
                case = outcome["cases"][vector["id"]]
                expected = vector.get("expect", "accepted")
                with self.subTest(variant=name, vector=vector["id"]):
                    self.assertEqual((case["expected"], case["status"]), (expected, "passed"))
                    self.assertEqual(set(case["engines"]), set(engines))
                    self.assertEqual([case["engines"][engine]["status"] for engine in engines],
                                     [expected] * len(engines))

    @unittest.skipUnless(find_spec("tx_engine"), "requires chain-gang")
    def test_cli_script_vector_mismatch_keeps_results_and_artifact_deltas(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = _vector_request(root, candidate_padding="4d" * 64)
            code, report = _run_request(root, request)

        self.assertEqual(code, 2, report)
        self.assertEqual((report["schema"], report["status"]), (SCHEMA, "failed"))
        self.assertEqual(report["variants"]["literal"]["script_test"]["status"], "passed")
        self.assertLess(report["comparisons"]["compact"]["artifacts"]["script"]["delta_bytes"], 0)
        outcome = report["variants"]["compact"]["script_test"]
        self.assertEqual(outcome["status"], "failed")
        mismatch = outcome["cases"]["zero-byte"]
        self.assertEqual((mismatch["expected"], mismatch["status"]), ("accepted", "failed"))
        self.assertEqual(mismatch["engines"]["chain_gang"]["status"], "rejected")
        self.assertEqual(outcome["cases"]["oversized-item"]["status"], "passed")

    def test_cli_rejects_invalid_script_vector_requests(self):
        malformed = (
            ("odd hex", [{"id": "a", "inputs_hex": ["0"], "outputs_hex": []}]),
            ("duplicate ids", [{"id": "a", "inputs_hex": [], "outputs_hex": []}] * 2),
            ("unsupported verdict", [{"id": "a", "inputs_hex": [], "outputs_hex": [], "expect": True}]),
        )
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for label, vectors in malformed:
                with self.subTest(label=label):
                    request = _vector_request(root)
                    request["script_test"]["vectors"] = vectors
                    code, report = _run_request(root, request)
                    self.assertEqual(code, 2)
                    self.assertEqual((report["schema"], report["status"]), (SCHEMA, "failed"))
                    self.assertIn("diagnostic", report)
                    self.assertNotIn("variants", report)

    def test_cli_rejects_script_vectors_for_a_mixed_script_and_wasm_comparison(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = _vector_request(root)
            (root / "wasm.json").write_text(json.dumps({
                "schema": BUILD_REQUEST, "kind": "wasm", "source": "lock.fth", "entry": "lock",
            }), encoding="utf-8")
            request["variants"]["wasm"] = {"build": "wasm.json"}
            code, report = _run_request(root, request)

        self.assertEqual(code, 2)
        self.assertEqual((report["schema"], report["status"]), (SCHEMA, "failed"))
        self.assertIn("script_test", report["diagnostic"]["message"])

    def test_named_template_artifacts_pair_by_role_across_a_path_change(self):
        def receipt(name, *, size, compressed):
            record = {"bytes": 1, "sha256": "a" * 64}
            template = {"script": f"{name}.script", "slots": f"{name}.slots.json"}
            artifacts = {"contract.wasm": record, "abi.json": record, template["slots"]: record,
                         template["script"]: {**record, "bytes": size}}
            if compressed:
                template["compressed"] = f"{name}.zlib"
                artifacts[template["compressed"]] = record
            return {"schema": "4thgraph.build/1", "status": "passed", "kind": "wasm", "package": {
                "schema": "4thgraph.forth-wasm-package/1", "artifacts": artifacts,
                "script_templates": {"payment": template},
            }}

        old = build_artifacts(receipt("old", size=10, compressed=False))
        new = build_artifacts(receipt("new", size=9, compressed=True))
        rows = compare_artifacts(old, new)
        self.assertEqual(rows["template:payment:script"]["delta_bytes"], -1)
        self.assertEqual(rows["template:payment:compressed"]["status"], "added")
        self.assertEqual(rows["template:payment:slots"]["status"], "unchanged")
        self.assertEqual(rows["abi"]["status"], "unchanged")

    def test_spend_comparison_keeps_unmeasured_values_and_checks_fixture(self):
        before = {"layout": [1, 1], "transaction_version": 2, "sighashes": ["61"], "fee_fixture_sats": 100,
                  "transaction_bytes": 16, "previous_lock_bytes": [4], "lock_bytes": [4], "unlock_bytes": [6],
                  "chain_gang": {"median_ms": 2.0}, "bsv_node": {"median_ms": None},
                  "fixture": {"locktime": 0, "previous_output_values_sats": [1100], "output_values_sats": [1000]},
                  "stack_input_zero": {"unavailable": "unsupported operation"}}
        after = {**before, "transaction_bytes": 12, "previous_lock_bytes": [3], "lock_bytes": [3], "unlock_bytes": [3],
                 "chain_gang": {"median_ms": 3.0}, "stack_input_zero": {"combined_payload_bytes": 20}}
        row = _spend_deltas({"fixture": before}, {"fixture": after})["fixture"]
        self.assertEqual(row["transaction_bytes"]["percent_change"], -25)
        self.assertEqual(row["previous_lock_bytes"][0]["delta"], -1)
        self.assertEqual(row["total_unlock_bytes"]["delta"], -3)
        self.assertNotIn("bsv_node_median_ms", row)
        self.assertIsNone(row["stack_input_zero"]["combined_payload_bytes"]["delta"])
        with self.assertRaisesRegex(ValueError, "fixture differs"):
            _spend_deltas({"fixture": before}, {"fixture": {**after, "fixture": {**after["fixture"], "locktime": 1}}})
