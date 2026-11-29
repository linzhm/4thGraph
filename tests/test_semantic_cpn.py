from dataclasses import replace
import unittest

from fourthgraph.workflow.semantic_cpn import (
    Arc, Marking, Net, NotEnabled, Place, Rejected, SemanticError, Token, Transition,
)


class SemanticCPNTests(unittest.TestCase):
    def setUp(self):
        self.transition = Transition(
            "advance", "ADVANCE?",
            (Arc("current", "counter", "consume"), Arc("proof", "evidence", "read")),
            (Arc("next", "counter", "produce"),), "ab" * 32,
            roles=("holder",), source="counter.fth:4",
        )
        self.net = Net((Place("counter", "resource", "u32"),
                        Place("evidence", "evidence", "bytes")), (self.transition,))
        self.marking = Marking((Token("state-1", "counter", 99),
                                Token("evidence-1", "evidence", b"witness")))
        self.binding = {"current": "state-1", "proof": "evidence-1"}

    def test_canonical_round_trip_and_relation_binding(self):
        self.assertEqual(Net.decode(self.net.encode()), self.net)
        changed = Net(self.net.places, (replace(self.transition, relation_sha256="cd" * 32),))
        self.assertNotEqual(self.net.digest, changed.digest)
        with self.assertRaises(SemanticError):
            Net.decode(self.net.encode() + b" ")
        with self.assertRaises(SemanticError):
            Net(self.net.places, (replace(self.transition, relation_sha256=""),))

    def test_consumption_read_evidence_and_noncanonical_forth_true(self):
        result = self.net.fire(self.marking, "advance", self.binding, ("state-2",),
                               lambda transition, values: (values[0] + 1, 2), roles=("holder",))
        self.assertEqual(result.tokens, (Token("evidence-1", "evidence", b"witness"),
                                         Token("state-2", "counter", 100)))
        self.assertFalse(self.net.enabled(result, "advance", self.binding, ("holder",)))
        with self.assertRaises(SemanticError):
            self.net.fire(result, "advance", {"current": "state-2", "proof": "evidence-1"},
                          ("state-1",), lambda transition, values: (101, -1), roles=("holder",))

    def test_waiting_rejection_and_exception_preserve_original_marking(self):
        self.assertFalse(self.net.enabled(self.marking, "advance", self.binding))
        with self.assertRaises(NotEnabled):
            self.net.fire(self.marking, "advance", self.binding, ("state-2",),
                          lambda transition, values: (100, -1))
        for evaluator, error in ((lambda t, v: (100, 0), Rejected),
                                 (lambda t, v: (2**32, -1), SemanticError),
                                 (lambda t, v: (100, True), SemanticError),
                                 (lambda t, v: (100,), SemanticError)):
            with self.subTest(evaluator=evaluator), self.assertRaises(error):
                self.net.fire(self.marking, "advance", self.binding, ("state-2",), evaluator, ("holder",))
            self.assertEqual(self.marking.tokens[0].value, 99)
            self.assertNotIn("state-2", self.marking.seen)

    def test_resource_cannot_be_double_consumed_or_read_as_evidence(self):
        doubled = replace(self.transition, inputs=(Arc("a", "counter", "consume"),
                                                   Arc("b", "counter", "consume")))
        net = Net(self.net.places, (doubled,))
        with self.assertRaisesRegex(SemanticError, "consumed twice"):
            net.enabled(self.marking, "advance", {"a": "state-1", "b": "state-1"}, ("holder",))
        with self.assertRaisesRegex(SemanticError, "must be consumed"):
            Net(self.net.places, (replace(self.transition, inputs=(Arc("a", "counter", "read"),)),))

    def test_inputs_are_passed_in_port_order(self):
        transition = replace(self.transition, inputs=(Arc("proof", "evidence", "read"),
                                                       Arc("current", "counter", "consume")))
        net = Net(self.net.places, (transition,))
        def evaluator(_transition, values):
            self.assertEqual(values, (b"witness", 99))
            return (100, -1)
        net.fire(self.marking, "advance", self.binding, ("new",), evaluator, ("holder",))


if __name__ == "__main__":
    unittest.main()
