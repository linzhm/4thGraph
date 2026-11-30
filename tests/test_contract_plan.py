from hashlib import sha256
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import unittest

from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.contract_plan import main, node_view, plan, simulate
from fourthgraph.workflow.semantic_cpn import Place, SemanticError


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

TWO_INPUTS = '''DECIMAL
: COMBINE ( left right -- value flag ) SWAP 10 * + -1 ;
: CONTRACT ( -- contract )
  ['] COMBINE 4G-CONTRACT
  S" left" 4G-U32 S" left-state" 4G-PUBLIC 4G-CONSUME
  S" right" 4G-U32 S" right-state" 4G-PUBLIC 4G-CONSUME
  S" next" 4G-U32 S" end" 4G-PUBLIC 4G-PRODUCE
  4G-ACCEPT-FLAG S" holder" 4G-AUTHORIZE ;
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

    def test_node_only_cli_preserves_roles_types_and_evidence_scope(self):
        args = [str(SOURCE), "--entry", "COUNTER", "--value", "4"]
        for roles, state in ((["--role", "holder"], "accepted"), ([], "waiting")):
            full = StringIO()
            with redirect_stdout(full):
                main([*args, *roles])
            small = StringIO()
            with redirect_stdout(small):
                main([*args, *roles, "--node", "COUNTER"])
            report, view = json.loads(full.getvalue()), json.loads(small.getvalue())
            self.assertEqual(view["graph_sha256"], report["graph_sha256"])
            self.assertEqual(view["graph_simulation_status"], state)
            self.assertEqual(view["execution_binding"], "unbound")
            self.assertEqual(view["node"]["word"], "advance?")
            self.assertEqual(view["node"]["roles"], ["holder"])
            self.assertTrue(view["node"]["accept_flag"])
            self.assertTrue(view["node"]["source"])
            for kind, port, mode in (("inputs", "current", "consume"), ("outputs", "next", "produce")):
                arc, = view["node"][kind]
                self.assertEqual((arc["port"], arc["value_type"], arc["mode"]), (port, "u32", mode))
                self.assertEqual(arc["place"], "counter-state")
                self.assertEqual(arc["adjacent_arcs"], [])
            self.assertNotIn("graph", view)
            self.assertNotIn("simulation", view)
            compact_full = json.dumps(report, separators=(",", ":"))
            self.assertLess(len(small.getvalue().encode()), len(compact_full.encode()))

    def test_node_view_includes_only_adjacent_arcs(self):
        _, net, report = plan(MULTI, "CONTRACT")
        first, middle, last = net.transitions
        first_only = node_view(report, first.name)["node"]
        peer, = first_only["outputs"][0]["adjacent_arcs"]
        self.assertEqual(peer, {"transition": middle.name, "port": "value", "mode": "consume"})
        self.assertNotIn(last.name, json.dumps(first_only))
        middle_only = node_view(report, middle.name)["node"]
        self.assertEqual(middle_only["inputs"][0]["adjacent_arcs"],
                         [{"transition": first.name, "port": "value", "mode": "produce"}])
        self.assertEqual(middle_only["outputs"][0]["adjacent_arcs"],
                         [{"transition": last.name, "port": "value", "mode": "consume"}])
        with self.assertRaisesRegex(SemanticError, "unknown CPN transition"):
            node_view(report, "missing")
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as ctx:
            main([str(SOURCE), "--entry", "COUNTER", "--node", "missing"])
        self.assertEqual(ctx.exception.code, 2)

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

    def test_simulation_rejects_transitions_without_the_original_bindings(self):
        contract, net, _ = plan(MULTI, "CONTRACT")
        first, second, last = net.transitions
        edits = (
            ((first, second), "transition count"),
            ((first,), "transition count"),
            ((first, second, last, replace(last, name="extra")), "transition count"),
            ((second, first, last), "contract order"),
            ((first, second, replace(last, accept_flag=False)), "acceptance flag"),
            ((replace(first, inputs=()), second, last), "port counts"),
        )
        for transitions, error in edits:
            with self.subTest(error=error), self.assertRaisesRegex(SemanticError, error):
                simulate(contract, replace(net, transitions=transitions), [9], ["holder"])

    def test_simulation_preserves_named_inputs_when_arcs_are_reordered(self):
        for source in (TWO_INPUTS, TWO_INPUTS.replace('S" right-state"', 'S" left-state"')):
            contract, net, _ = plan(source, "CONTRACT")
            transition, = net.transitions
            left, right = transition.inputs
            with self.subTest(shared_place=left.place == right.place):
                original = simulate(contract, net, [3, 7], ["holder"])
                self.assertEqual(original["outputs"][0]["value"], 37)
                edited = replace(net, transitions=(replace(transition, inputs=(right, left)),))
                result = simulate(contract, edited, [3, 7], ["holder"])
                self.assertEqual(result["status"], "accepted")
                self.assertFalse(result["graph_matches_contract"])
                self.assertEqual(result["outputs"][0]["value"], 73)

    def test_simulation_pairs_renamed_inputs_by_place_after_reserving_named_inputs(self):
        for source in (TWO_INPUTS, TWO_INPUTS.replace('S" right-state"', 'S" left-state"')):
            contract, net, _ = plan(source, "CONTRACT")
            transition, = net.transitions
            left, right = transition.inputs
            shared_place = left.place == right.place
            cases = (
                ((replace(right, port="renamed-right"), left), 73),
                ((replace(right, port="renamed-right"), replace(left, port="renamed-left")),
                 37 if shared_place else 73),
            )
            for inputs, expected in cases:
                with self.subTest(shared_place=shared_place, ports=tuple(arc.port for arc in inputs)):
                    edited = replace(net, transitions=(replace(transition, inputs=inputs),))
                    self.assertEqual(simulate(contract, edited, [3, 7], ["holder"])["outputs"][0]["value"],
                                     expected)

    def test_simulation_rejects_renamed_inputs_without_a_token_at_their_place(self):
        contract, net, _ = plan(TWO_INPUTS, "CONTRACT")
        transition, = net.transitions
        left, right = transition.inputs
        inputs = (left, replace(right, port="renamed-right", place=left.place))
        edited = replace(net, transitions=(replace(transition, inputs=inputs),))
        with self.assertRaisesRegex(SemanticError, "no unmatched input token at 'left-state'"):
            simulate(contract, edited, [3, 7], ["holder"])

    def test_simulation_binds_a_renamed_intermediate_input_at_its_edited_place(self):
        contract, net, _ = plan(MULTI, "CONTRACT")
        first, second, last = net.transitions
        first = replace(first, outputs=(replace(first.outputs[0], place="rerouted"),))
        second = replace(second, inputs=(replace(second.inputs[0], port="renamed", place="rerouted"),))
        edited = replace(net, places=(*net.places, Place("rerouted", "value", "cell")),
                         transitions=(first, second, last))
        self.assertEqual(simulate(contract, edited, [9], ["holder"])["outputs"][0]["value"], 20)

    def test_simulation_reports_actual_final_arcs_and_produced_tokens(self):
        multi, multi_net, _ = plan(MULTI, "CONTRACT")
        for contract, net, value, expected in ((self.contract, self.net, 4, 5), (multi, multi_net, 9, 20)):
            with self.subTest(stages=len(net.transitions)):
                earlier, last = net.transitions[:-1], net.transitions[-1]
                input_arc, = last.inputs
                output_arc, = last.outputs
                last = replace(last, outputs=(replace(output_arc, port="changed", place="alternate"),))
                edited = replace(net, places=(*net.places, Place("alternate", "resource", "u32")),
                                 transitions=(*earlier, last))
                result = simulate(contract, edited, [value], ["holder"])
                expected_outputs = [{"port": "changed", "place": "alternate", "value": expected}]
                self.assertEqual(result["status"], "accepted")
                self.assertFalse(result["graph_matches_contract"])
                self.assertEqual(result["outputs"], expected_outputs)

                # A read arc leaves an earlier token in the final marking.
                read = replace(last, inputs=(replace(input_arc, port="renamed-input", mode="read"),))
                places = tuple(replace(place, kind="value") if place.name == input_arc.place else place
                               for place in edited.places)
                with_read = replace(edited, places=places, transitions=(*earlier, read))
                self.assertEqual(simulate(contract, with_read, [value], ["holder"])["outputs"], expected_outputs)

    def test_unsupported_dynamic_builder_is_rejected(self):
        source = self.source.replace("4G-PUBLIC 4G-CONSUME", "4G-PUBLIC UNKNOWN 4G-CONSUME")
        with self.assertRaises(CompileError):
            plan(source, "COUNTER")

    def test_public_cli_dispatches_simulation_without_claiming_enforcement(self):
        from fourthgraph.cli import main as cli_main

        output = StringIO()
        with redirect_stdout(output):
            cli_main(["contract", str(SOURCE), "--entry", "COUNTER", "--value", "4", "--role", "holder"])
        report = json.loads(output.getvalue())
        self.assertEqual(report["simulation"]["status"], "accepted")
        self.assertEqual(report["simulation"]["outputs"][0]["value"], 5)
        self.assertIn("No transaction, signature, proof or Script", report["scope"])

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



if __name__ == "__main__":
    unittest.main()
