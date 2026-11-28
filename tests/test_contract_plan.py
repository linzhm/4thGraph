from hashlib import sha256
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest

from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.contract_plan import main, plan, simulate
from fourthgraph.workflow.semantic_cpn import SemanticError


SOURCE = Path(__file__).resolve().parents[1] / "projects/workflow-examples/contract-counter.fth"


class ContractPlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE.read_bytes().decode("utf-8")
        cls.contract, cls.net, cls.report = plan(cls.source, "COUNTER", source_path=SOURCE)

    def test_counter_graph_and_source_identity(self):
        transition, = self.net.transitions
        self.assertEqual(transition.inputs[0].place, transition.outputs[0].place)
        self.assertEqual((transition.inputs[0].mode, transition.outputs[0].mode), ("consume", "produce"))
        self.assertEqual(transition.roles, ("holder",))
        self.assertEqual(self.report["source_sha256"], sha256(self.source.encode()).hexdigest())
        self.assertEqual(self.report["graph_sha256"], self.net.digest)
        _, altered, _ = plan(self.source + "\n( revision )\n", "COUNTER")
        self.assertNotEqual(altered.digest, self.net.digest)

    def test_real_forth_word_drives_simulated_result(self):
        for current, expected, state in ((0, "accepted", 1), (99, "accepted", 100),
                                         (100, "rejected", None), (2**32 - 1, "rejected", None)):
            with self.subTest(current=current):
                result = simulate(self.contract, self.net, [current], ["holder"])
                self.assertEqual(result["status"], expected)
                if state is not None:
                    self.assertEqual(result["outputs"][0]["value"], state)
        self.assertEqual(simulate(self.contract, self.net, [1], [])["status"], "waiting")
        with self.assertRaises(SemanticError):
            simulate(self.contract, self.net, [2**32], ["holder"])

    def test_later_word_redefinition_does_not_change_contract(self):
        later = self.source + "\n: ADVANCE? ( u -- next flag ) 1+ 0 0= ;\n"
        contract, net, _ = plan(later, "COUNTER")
        self.assertEqual(simulate(contract, net, [100], ["holder"])["status"], "rejected")

    def test_unsupported_dynamic_builder_is_rejected(self):
        source = self.source.replace("4G-PUBLIC 4G-CONSUME", "4G-PUBLIC UNKNOWN 4G-CONSUME")
        with self.assertRaises(CompileError):
            plan(source, "COUNTER")

    def test_cli_builds_restricted_lock_from_same_source(self):
        from fourthgraph.replay.workflow import TestKeys
        from fourthgraph.workflow.contract_counter import compile_counter

        holder = TestKeys().public["alice"]
        output = StringIO()
        with redirect_stdout(output):
            main([str(SOURCE), "--entry", "COUNTER", "--counter-state", "0", "--holder-key", holder.hex()])
        report = json.loads(output.getvalue())
        lock = compile_counter(self.contract, state=0, owner_key=holder)
        self.assertEqual(report["graph_sha256"], self.net.digest)
        self.assertEqual(report["counter_lock"]["script_hex"], lock.script.hex())
        self.assertEqual(report["counter_lock"]["fee_sats"], 1000)


if __name__ == "__main__":
    unittest.main()
