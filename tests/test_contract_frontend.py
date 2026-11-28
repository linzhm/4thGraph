"""Contract source is parsed statically, with authenticated effects deferred."""

from pathlib import Path
import unittest

from fourthgraph.compiler.contract_frontend import parse_contract
from fourthgraph.compiler.source import CompileError, evaluate


SOURCE = '''DECIMAL
: ADVANCE? ( u -- next flag )
  DUP 100 U< IF
    1+ 0 0=
  ELSE
    0
  THEN ;

: COUNTER ( -- contract )
  ['] ADVANCE? 4G-CONTRACT
  S" current" 4G-U32 S" counter-state" 4G-PUBLIC 4G-CONSUME
  S" next" 4G-U32 S" counter-state" 4G-PUBLIC 4G-PRODUCE
  4G-ACCEPT-FLAG
  S" holder" 4G-AUTHORIZE ;
'''


class ContractFrontendTests(unittest.TestCase):
    def test_documented_contract_and_reference_vectors(self):
        contract = parse_contract(SOURCE, entry="counter", source_path=Path("counter.fth"))
        self.assertEqual(contract.name, "COUNTER")
        self.assertEqual((contract.word_source.line, contract.word_source.module), (2, "counter.fth"))
        self.assertEqual([(p.name, p.type, p.place, p.visibility) for p in contract.inputs],
                         [("current", "u32", "counter-state", "public")])
        self.assertEqual([(p.name, p.type, p.place, p.visibility) for p in contract.outputs],
                         [("next", "u32", "counter-state", "public")])
        self.assertEqual(contract.authorizers, ("holder",))
        self.assertTrue(contract.accept_flag)
        for value, expected in ((0, (1, -1)), (99, (100, -1)), (100, (100, 0)),
                                (2**32 - 1, (2**32 - 1, 0))):
            with self.subTest(value=value):
                self.assertEqual(evaluate(contract.word, value), expected)

    def test_preserves_actual_dictionary_binding_with_redefinitions(self):
        source = '''DECIMAL
: HELPER ( x -- y ) 1+ ;
: ADVANCE? ( x -- y flag ) HELPER -1 ;
: HELPER ( x -- y ) 1- ;
''' + SOURCE[SOURCE.index(': COUNTER'):]
        contract = parse_contract(source, entry="counter")
        self.assertEqual(evaluate(contract.word, 10), (11, -1))
        newer = source + '\n: ADVANCE? ( x -- y flag ) 2 + -1 ;\n'
        self.assertEqual(evaluate(parse_contract(newer, entry="counter").word, 10), (11, -1))

    def test_helper_stack_comments_are_checked_individually(self):
        source = '''DECIMAL
: HELPER ( x -- a b ) 1+ ;
: ADVANCE? ( x -- y flag ) HELPER -1 ;
''' + SOURCE[SOURCE.index(': COUNTER'):]
        with self.assertRaisesRegex(CompileError, 'body leaves'):
            parse_contract(source, entry="counter")

    def test_rejects_missing_or_ambiguous_contract_obligations(self):
        cases = (
            (SOURCE.replace('S" holder" 4G-AUTHORIZE', ''), 'explicit authorization'),
            (SOURCE.replace('4G-ACCEPT-FLAG', ''), 'acceptance flag'),
            (SOURCE.replace('4G-ACCEPT-FLAG', '4G-ACCEPT-FLAG 4G-ACCEPT-FLAG'), 'may appear once'),
            (SOURCE.replace('S" next"', 'S" current"'), 'duplicate port'),
            (SOURCE.replace('4G-PUBLIC', '4G-PRIVATE', 1), 'unsupported contract builder word'),
            (SOURCE.replace('4G-AUTHORIZE', '4G-AUTHORIZE S" holder" 4G-AUTHORIZE'), 'duplicate authorization'),
            (SOURCE.replace('S" holder"', 'S" "'), 'nonempty'),
        )
        for source, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(CompileError, message):
                parse_contract(source, entry="counter")

    def test_rejects_unbound_and_host_effects_without_running_them(self):
        cases = (
            ('REQUIRE /tmp/side-effect.fth\n' + SOURCE, 'only DECIMAL'),
            (SOURCE.replace("['] ADVANCE?", "['] MISSING"), 'undefined business word'),
            (SOURCE.replace('4G-ACCEPT-FLAG', '4G-ACCEPT-FLAG BYE'), 'unsupported contract builder word'),
            (SOURCE.replace('DUP 100 U<', 'DUP bsv-lookup-utxo'), 'expected stack suffix'),
            (': 4G-U32 ( -- x ) 1 ;\n' + SOURCE, 'redefinition of a contract builder'),
            (': 4G-AUTHORIZE ( a b c -- a ) 2DROP ;\n' + SOURCE, 'redefinition of a contract builder'),
            (": ['] ( -- ) ;\n" + SOURCE, 'redefinition of a contract builder'),
            (': DECIMAL ( -- ) ;\n' + SOURCE, 'redefinition of a contract builder'),
        )
        for source, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(CompileError, message):
                parse_contract(source, entry="counter")

    def test_requires_word_port_arity_and_balanced_builder_stack(self):
        with self.assertRaisesRegex(CompileError, 'ports do not match'):
            parse_contract(SOURCE.replace('( u -- next flag )', '( u extra -- next flag )')
                           .replace('DUP 100 U<', 'DROP DUP 100 U<'), entry="counter")
        with self.assertRaisesRegex(CompileError, 'requires a contract and role'):
            parse_contract(SOURCE.replace('4G-ACCEPT-FLAG', '4G-ACCEPT-FLAG 4G-U32'), entry="counter")

    def test_definition_shadowing_of_entry_is_not_silently_ignored(self):
        source = SOURCE + '\n: COUNTER ( u -- u ) 1+ ;\n'
        with self.assertRaisesRegex(CompileError, 'undefined contract builder'):
            parse_contract(source, entry="counter")


if __name__ == "__main__":
    unittest.main()
