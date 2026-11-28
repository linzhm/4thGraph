"""Test the experimental counter circuit against its source relation."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.compiler.contract_frontend import parse_contract
from fourthgraph.compiler.source import evaluate
from fourthgraph.verification.circuit_tools import CIRCOM_PACKAGE, SNARKJS_PACKAGE
from fourthgraph.verification.contract_counter_circuit import circuit_source, describe, digest_limbs


SOURCE = Path(__file__).resolve().parents[1] / "projects/workflow-examples/contract-counter.fth"


class CounterCircuitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE.read_text(encoding="utf-8")
        cls.contract = parse_contract(cls.source, entry="COUNTER", source_path=SOURCE)

    def test_only_the_checked_relation_can_generate_the_circuit(self):
        self.assertEqual(circuit_source(self.contract), circuit_source(self.contract))
        result = describe(self.contract)
        self.assertFalse(result["candidate_eligible"])
        self.assertIn("authenticated transaction", result["reason"])
        altered = parse_contract(self.source.replace("100 U<", "99 U<"), entry="COUNTER")
        with self.assertRaisesRegex(ValueError, "documented ADVANCE"):
            circuit_source(altered)

    def test_digest_limbs_are_injective(self):
        raw = bytes(range(32))
        lo, hi = digest_limbs(raw)
        self.assertEqual(lo.to_bytes(16, "little") + hi.to_bytes(16, "little"), raw)
        for invalid in (b"", bytes(31), bytes(33), "a" * 32):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                digest_limbs(invalid)

    @unittest.skipUnless(os.environ.get("FOURTHGRAPH_COUNTER_CIRCUIT_TEST"), "requires Circom and snarkjs")
    def test_real_r1cs_witnesses_and_range_rejections(self):
        with TemporaryDirectory(prefix="4thgraph-counter-circuit-") as temp:
            directory = Path(temp)
            (directory / "counter.circom").write_bytes(circuit_source(self.contract))

            def run(package, program, *args):
                return subprocess.run(["npx", "--yes", f"--package={package}", program, *map(str, args)],
                                      cwd=directory, capture_output=True, text=True)

            result = run(CIRCOM_PACKAGE, "circom2", "counter.circom", "--r1cs", "--sym", "--wasm",
                         "--O1", "--prime", "bls12381")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            rows = [row.split(",") for row in (directory / "counter.sym").read_text().splitlines()]
            self.assertEqual(tuple((int(row[1]), row[3]) for row in rows[:5]),
                             tuple(enumerate(("main.next", "main.accepted", "main.current", "main.bindLo",
                                              "main.bindHi"), 1)))
            wasm = directory / "counter_js/counter.wasm"

            def witness(current, lo=0, hi=0):
                (directory / "input.json").write_text(json.dumps({"current": str(current),
                                                                   "bindLo": str(lo), "bindHi": str(hi)}))
                return run(SNARKJS_PACKAGE, "snarkjs", "wtns", "calculate", wasm, "input.json", "witness.wtns")

            for current in (0, 1, 98, 99):
                with self.subTest(current=current):
                    result = witness(current, 2**128 - 1, 1)
                    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                    checked = run(SNARKJS_PACKAGE, "snarkjs", "wtns", "check", "counter.r1cs", "witness.wtns")
                    self.assertEqual(checked.returncode, 0, checked.stderr + checked.stdout)
                    exported = run(SNARKJS_PACKAGE, "snarkjs", "wtns", "export", "json", "witness.wtns", "witness.json")
                    self.assertEqual(exported.returncode, 0, exported.stderr + exported.stdout)
                    assignment = json.loads((directory / "witness.json").read_text())
                    next_value, flag = evaluate(self.contract.word, current)
                    self.assertNotEqual(flag, 0)
                    self.assertEqual(list(map(int, assignment[1:6])), [next_value, 1, current, 2**128 - 1, 1])
            for current, lo, hi in ((100, 0, 0), (2**32 - 1, 0, 0), (2**32, 0, 0),
                                    (0, 2**128, 0), (0, 0, 2**128)):
                with self.subTest(current=current, lo=lo, hi=hi):
                    self.assertNotEqual(witness(current, lo, hi).returncode, 0)


if __name__ == "__main__":
    unittest.main()
