"""Contract source is parsed statically, with authenticated effects deferred."""

from pathlib import Path
from hashlib import sha256
import unittest
from unittest.mock import patch

from fourthgraph.compiler.contract_frontend import CONTRACT_LIBRARY_SHA256, linear_stages, parse_contract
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

MULTI = '''DECIMAL
: INC ( x -- y ) 1+ ;
: DOUBLE ( x -- y ) 2 * ;
: FINISH ( x -- y flag ) DUP 100 U< IF 0 0= ELSE 0 THEN ;
: FLOW ( x -- y flag ) INC DOUBLE FINISH ;
: INC ( x -- y ) 1- ;
: CONTRACT ( -- contract )
  ['] FLOW 4G-CONTRACT
  S" current" 4G-U32 S" start" 4G-PUBLIC 4G-CONSUME
  S" next" 4G-U32 S" end" 4G-PUBLIC 4G-PRODUCE
  4G-ACCEPT-FLAG
  S" holder" 4G-AUTHORIZE ;
'''


class ContractFrontendTests(unittest.TestCase):
    def test_only_pinned_bundled_contract_library_is_admitted(self):
        source = 'REQUIRE stdlib/contract.fth\n' + SOURCE
        contract = parse_contract(source, entry="counter")
        self.assertEqual(contract.dependency_sha256, CONTRACT_LIBRARY_SHA256)
        self.assertEqual(contract.source_sha256, sha256(source.encode()).hexdigest())
        self.assertIsNone(parse_contract(SOURCE, entry="counter").dependency_sha256)
        with patch('fourthgraph.compiler.contract_frontend.CONTRACT_LIBRARY_SHA256', '0' * 64):
            with self.assertRaisesRegex(CompileError, 'not the audited'):
                parse_contract(source, entry="counter")
        invalid = (
            'REQUIRE stdlib/other.fth\n' + SOURCE,
            'DECIMAL REQUIRE stdlib/contract.fth\n' + SOURCE,
            'REQUIRE stdlib/contract.fth DECIMAL\n' + SOURCE,
            SOURCE + '\nREQUIRE stdlib/contract.fth\n',
        )
        for candidate in invalid:
            with self.subTest(source=candidate), self.assertRaises(CompileError):
                parse_contract(candidate, entry="counter")

    def test_linear_stages_preserve_bound_words_and_source_order(self):
        contract = parse_contract(MULTI, entry="contract", source_path=Path("multi.fth"))
        stages = linear_stages(contract)
        self.assertEqual(tuple(stage.name for stage in stages), ("inc@0", "double@1", "finish@2"))
        self.assertEqual([(stage.source.line, stage.source.column) for stage in stages],
                         [(5, 24), (5, 28), (5, 35)])
        self.assertTrue(all(stage.source.module == "multi.fth" for stage in stages))
        self.assertEqual(evaluate(stages[0].word, 9), (10,))
        self.assertEqual(evaluate(contract.word, 9), (20, -1))
        self.assertFalse(contract.allow_split)

    def test_coordinates_survive_same_line_definitions_and_multiline_effects(self):
        source = MULTI.replace(";\n: FLOW ( x -- y flag )", ";  : FLOW ( initial\n  -- next ok )")
        contract = parse_contract(source, entry="contract")
        flow_line = source.splitlines()[3]
        self.assertEqual((contract.word_source.line, contract.word_source.column),
                         (4, flow_line.index("FLOW") + 1))
        self.assertEqual([(stage.source.line, stage.source.column) for stage in linear_stages(contract)],
                         [(5, 16), (5, 20), (5, 27)])

    def test_split_permission_is_explicit_and_single(self):
        with_split = MULTI.replace('S" holder" 4G-AUTHORIZE',
                                   'S" holder" 4G-AUTHORIZE 4G-ALLOW-SPLIT')
        self.assertTrue(parse_contract(with_split, entry="contract").allow_split)
        with self.assertRaisesRegex(CompileError, 'may appear once'):
            parse_contract(with_split.replace('4G-ALLOW-SPLIT', '4G-ALLOW-SPLIT 4G-ALLOW-SPLIT'),
                           entry="contract")

    def test_linear_stage_extraction_rejects_unsafe_stack_shapes(self):
        for expression in ("INC DUP DOUBLE FINISH", "INC 1+ FINISH", "FINISH"):
            with self.subTest(expression=expression):
                source = MULTI.replace('INC DOUBLE FINISH ;', expression + ' ;')
                if expression == "INC DUP DOUBLE FINISH":
                    source = source.replace('( x -- y flag ) INC DUP', '( x -- x y flag ) INC DUP')
                    with self.assertRaises(CompileError):
                        parse_contract(source, entry="contract")
                else:
                    contract = parse_contract(source, entry="contract")
                    with self.assertRaises(CompileError):
                        linear_stages(contract)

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

    def test_builder_shadowing_respects_business_bindings_in_source_order(self):
        entry = SOURCE[SOURCE.index(": COUNTER"):]
        prefix = (
            ": PICK ( -- y ) 7 ;\n"
            ": ORIGINAL ( x -- y flag ) PICK 7 = ;\n"
            + entry.replace(": COUNTER", ": PICK").replace("['] ADVANCE?", "['] ORIGINAL")
        )
        before = parse_contract(prefix + entry.replace("['] ADVANCE?", "['] ORIGINAL"), entry="counter")
        self.assertEqual(evaluate(before.word, 10), (10, -1))
        with self.assertRaisesRegex(CompileError, "business word must be deployable Script"):
            parse_contract(prefix + ": ADVANCE? ( x -- y flag ) PICK 7 = ;\n" + entry, entry="counter")
        with self.assertRaisesRegex(CompileError, "undefined business word"):
            parse_contract(prefix + entry.replace("['] ADVANCE?", "['] PICK"), entry="counter")
        restored = parse_contract(
            prefix + ": PICK ( -- y ) 8 ;\n: ADVANCE? ( x -- y flag ) PICK 8 = ;\n" + entry,
            entry="counter",
        )
        self.assertEqual(evaluate(restored.word, 10), (10, -1))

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
            ('REQUIRE /tmp/side-effect.fth\n' + SOURCE, 'only line-leading REQUIRE'),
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
