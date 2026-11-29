from hashlib import sha256
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.contract_plan import main, plan, simulate
from fourthgraph.workflow.semantic_cpn import SemanticError


SOURCE = Path(__file__).resolve().parents[1] / "projects/workflow-examples/contract-counter.fth"
MULTI = '''DECIMAL
: INC ( x -- y ) 1+ ;
: DOUBLE ( x -- y ) 2 * ;
: FINISH ( x -- y flag ) DUP 100 U< IF 0 0= ELSE 0 THEN ;
: FLOW ( x -- y flag ) INC DOUBLE FINISH ;
: CONTRACT ( -- contract )
  ['] FLOW 4G-CONTRACT
  S" current" 4G-U32 S" start" 4G-PUBLIC 4G-CONSUME
  S" next" 4G-U32 S" end" 4G-PUBLIC 4G-PRODUCE
  4G-ACCEPT-FLAG S" holder" 4G-AUTHORIZE ;
'''

PARTITION = '''DECIMAL
: ADD-ONE ( n -- n ) 1+ DUP 4294967296 = IF DROP 0 THEN ;
: SCALE ( n -- n ) DUP + DUP 4294967296 U< 0= IF 4294967296 - THEN ;
: ACCEPT ( n -- n flag ) 0 0= ;
: RUN ( n -- n flag ) ADD-ONE SCALE ACCEPT ;
: CONTRACT ( -- contract )
  ['] RUN 4G-CONTRACT
  S" current" 4G-U32 S" counter-state" 4G-PUBLIC 4G-CONSUME
  S" next" 4G-U32 S" counter-state" 4G-PUBLIC 4G-PRODUCE
  4G-ACCEPT-FLAG S" holder" 4G-AUTHORIZE 4G-ALLOW-SPLIT ;
'''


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

    def test_imported_library_digest_is_recorded_in_graph_identity(self):
        from fourthgraph.compiler.contract_frontend import CONTRACT_LIBRARY_SHA256
        imported = 'REQUIRE stdlib/contract.fth\n' + self.source
        _, net, report = plan(imported, 'COUNTER')
        self.assertEqual(report['dependency_sha256'], CONTRACT_LIBRARY_SHA256)
        self.assertEqual(report['source_sha256'], sha256(imported.encode()).hexdigest())
        self.assertEqual(report['graph_sha256'], net.digest)
        self.assertNotEqual(net.digest, self.net.digest)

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

    def test_simulation_allows_edited_graph_and_reports_source_difference(self):
        transition, = self.net.transitions
        self.assertTrue(simulate(self.contract, self.net, [1], ["holder"])["graph_matches_contract"])
        for changed in (replace(transition, roles=()),
                        replace(transition, relation_sha256="0" * 64)):
            with self.subTest(transition=changed):
                edited = replace(self.net, transitions=(changed,))
                result = simulate(self.contract, edited, [1], ["holder"])
                self.assertEqual(result["status"], "accepted")
                self.assertFalse(result["graph_matches_contract"])
                self.assertIn("contract-bound Forth", result["calculation_source"])
        edited = replace(self.net, transitions=(replace(transition, roles=()),))
        self.assertEqual(simulate(self.contract, edited, [1], [])["status"], "accepted")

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

    def test_bound_calls_form_semantic_graph_without_transaction_slots(self):
        contract, net, report = plan(MULTI, "CONTRACT")
        self.assertEqual([item.word for item in net.transitions], ["inc", "double", "finish"])
        self.assertEqual([place.kind for place in net.places], ["resource", "resource", "value", "value"])
        self.assertFalse(report["contract"]["allow_split"])
        self.assertEqual(simulate(contract, net, [9], ["holder"])["outputs"][0]["value"], 20)
        self.assertEqual(simulate(contract, net, [49], ["holder"])["status"], "rejected")
        self.assertEqual(simulate(contract, net, [9], [])["status"], "waiting")
        amended = MULTI.replace('S" holder" 4G-AUTHORIZE',
                                'S" holder" 4G-AUTHORIZE 4G-ALLOW-SPLIT')
        _, permitted, second = plan(amended, "CONTRACT")
        self.assertTrue(second["contract"]["allow_split"])
        self.assertNotEqual(permitted.digest, net.digest)

    def test_cli_layout_exploration_reports_real_locks_and_costs(self):
        from fourthgraph.replay.workflow import TestKeys
        from fourthgraph.workflow.contract_partition import compile_partition
        holder = TestKeys().public['alice']
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'partition.fth'
            path.write_text(PARTITION)
            output = StringIO()
            with redirect_stdout(output):
                main([str(path), '--entry', 'CONTRACT', '--explore-layouts',
                      '--state', '19', '--holder-key', holder.hex(), '--fee-sats', '50'])
            report = json.loads(output.getvalue())
            exploration = report['layout_exploration']
            contract, net, _ = plan(PARTITION, 'CONTRACT', source_path=path)
            locks = compile_partition(contract, owner_key=holder, fee_sats=50)
            self.assertEqual(report['source_sha256'], sha256(PARTITION.encode()).hexdigest())
            self.assertEqual(report['graph_sha256'], net.digest)
            self.assertIsNone(report['dependency_sha256'])
            self.assertIn('not declared by the Forth contract', exploration['funding_requirement'])
            for candidate, mode, count in zip(exploration['candidates'], ('fused', 'serial'), (1, 3), strict=True):
                initial = locks[mode].script(0, 19)
                self.assertEqual(candidate['initial_script_hex'], initial.hex())
                self.assertEqual(candidate['initial_script_sha256'], sha256(initial).hexdigest())
                self.assertEqual(candidate['locking_script_bytes_by_phase']['0'], len(initial))
                self.assertEqual(candidate['code_sha256'], locks[mode].code_sha256)
                self.assertEqual(candidate['transaction_count'], count)
                self.assertEqual(candidate['holder_signatures'], count)
                self.assertEqual(candidate['total_fixed_fees_sats'], 50 * count)
                self.assertIsNone(candidate['stack_peak'])
                self.assertIsNone(candidate['transaction_bytes'])
            self.assertIn('--explore-layouts', exploration['reproduce'])

            path.write_text(PARTITION.replace('4G-ALLOW-SPLIT', ''))
            output = StringIO()
            with redirect_stdout(output):
                main([str(path), '--entry', 'CONTRACT', '--explore-layouts',
                      '--state', '19', '--holder-key', holder.hex()])
            rejected = json.loads(output.getvalue())['layout_exploration']['candidates'][1]
            self.assertEqual(rejected['status'], 'eliminated')
            self.assertIn('intermediate state', rejected['reason'])

    def test_cli_layout_exploration_rejects_unsupported_profile(self):
        from fourthgraph.replay.workflow import TestKeys
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'unsupported.fth'
            path.write_text(MULTI)
            stderr = StringIO()
            with redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                main([str(path), '--entry', 'CONTRACT', '--explore-layouts', '--state', '0',
                      '--holder-key', TestKeys().public['alice'].hex()])
            self.assertEqual(raised.exception.code, 2)
            self.assertIn('profile requires', stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
