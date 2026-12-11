"""Compile Forth words that construct Bitcoin Script at build or instantiation time."""

from operator import and_, or_, xor
from pathlib import Path

from fourthgraph.bsv.script import OPS, number, push, script_operations, tile_top

from fourthgraph.compiler.formula.lowering import compile_formula, validate_formula_passes
from fourthgraph.compiler.script.byte_interleave import interleave_bytes
from fourthgraph.compiler.script.constants import compact_push
from fourthgraph.compiler.script.fixed_bytes import push_constant, rotate_left, xor_mask
from fourthgraph.compiler.script.numeric_lanes import positive_lane_bias
from fourthgraph.compiler.script.peephole import compact_stack_moves
from fourthgraph.compiler.script.record_compaction import compact_record_prefixes
from fourthgraph.compiler.script.source import read_assertion_graph
from fourthgraph.compiler.source import MAX_EXPANSION, CompileError, Located, SourceCompiler, Word, evaluate, named_token
from fourthgraph.compiler.formula.source import read_formula
from fourthgraph.stdlib import WALLET_BACKEND
from fourthgraph.compiler.wordsets import CELL_MODULUS, script_word, signed_remainder, wrap_cell


def repeat(code, count):
    if not 0 <= count <= 256:
        raise CompileError("Script repetition must be between 0 and 256")
    return code * count


def unsigned_le_bytes(value, width):
    """Encode a nonnegative build-time cell in a checked, fixed byte width."""
    if not 0 <= width <= 8:
        raise CompileError("byte width must be between 0 and 8")
    if not 0 <= value < (1 << (8 * width)):
        raise CompileError("value does not fit unsigned byte width")
    return value.to_bytes(width, "little")


def append_tile(code, count):
    try:
        return code + tile_top(count)
    except ValueError as error:
        raise CompileError(str(error)) from error


def repeat_bytes(data, count):
    if not 0 <= count <= MAX_EXPANSION:
        raise CompileError(f"byte repetition must be between 0 and {MAX_EXPANSION}")
    return data * count


def bytes_slice(data, start, count):
    if not 0 <= start <= len(data) or not 0 <= count <= len(data) - start:
        raise CompileError("byte slice out of bounds")
    return data[start:start + count]


def unsigned_byte(data):
    if len(data) != 1:
        raise CompileError("byte>cell requires exactly one byte")
    return data[0]


def unsigned_le_cell(data):
    if len(data) > 8:
        raise CompileError("bytes>u64-le requires at most eight bytes")
    return wrap_cell(int.from_bytes(data, "little"))


def cell_quotient(value, divisor):
    if not divisor:
        raise CompileError("division by zero")
    magnitude = abs(value) // abs(divisor)
    return wrap_cell(-magnitude if (value < 0) != (divisor < 0) else magnitude)


def cell_remainder(value, divisor):
    if not divisor:
        raise CompileError("division by zero")
    return signed_remainder(value, divisor)


def shift_cell(value, count, *, right=False):
    if not 0 <= count < 64:
        raise CompileError("cell shift must be between 0 and 63")
    if right:
        return wrap_cell((value % CELL_MODULUS) >> count)
    return wrap_cell(value << count)


def concatenate_scripts(left, right):
    # Use binary dispatch for Script fragments that carry link spans.
    if isinstance(left, bytes) and isinstance(right, bytes):
        return left + right
    return bytes.__add__(left, right)


_SIGNATURE_OPS = frozenset(bytes([OPS[name]]) for name in (
    "OP_CODESEPARATOR", "OP_CHECKSIG", "OP_CHECKSIGVERIFY", "OP_CHECKMULTISIG", "OP_CHECKMULTISIGVERIFY",
))


def compact_fragment(code):
    if type(code) is not bytes:
        raise CompileError("stack compaction requires an unlinked Script fragment")
    try:
        signature_op = any(operation in _SIGNATURE_OPS for operation in script_operations(code))
    except ValueError as error:
        raise CompileError(str(error)) from error
    if signature_op:
        raise CompileError("stack compaction requires a fragment without signature or code separator opcodes")
    return compact_stack_moves(code, conservative=True)


def build_word(takes, gives, run):
    return script_word(takes, gives, None, run, build_only=True)


def emit_opcode(opcode):
    return build_word("script", "script", lambda code: code + bytes([opcode]))


SCRIPT_WORDS = {
    name.lower().replace("_", "-"): emit_opcode(opcode)
    for name, opcode in OPS.items()
} | {
    "bsv-empty": build_word("", "script", bytes),
    "bsv-push": build_word("script bytes", "script", lambda code, data: code + push(data)),
    "bsv-push-compact": build_word("script bytes", "script", lambda code, data: code + compact_push(data)),
    "bsv-push-constant": build_word("script bytes", "script", push_constant),
    "bsv-num": build_word("script cell", "script", lambda code, value: code + number(value)),
    "bsv-num-be": build_word("script bytes", "script",
                             lambda code, data: code + number(int.from_bytes(data, "big"))),
    "bsv-cat-code": build_word("script script", "script", concatenate_scripts),
    "bsv-compact-record-prefixes": build_word("script cell cell cell", "script", compact_record_prefixes),
    "bsv-compact-stack": build_word("script", "script", compact_fragment),
    "bsv-repeat-code": build_word("script cell", "script", repeat),
    "bsv-tile-top": build_word("script cell", "script", append_tile),
    "bsv-interleave-bytes": build_word("script cell", "script", interleave_bytes),
    "bsv-rotl-bits": build_word("script cell cell", "script", rotate_left),
    "bsv-xor-mask": build_word("script bytes", "script", xor_mask),
    "bsv-positive-lane-bias": build_word("bytes cell cell", "bytes", positive_lane_bias),
    "script>bytes": build_word("script", "bytes", bytes),
    "script-size": build_word("script", "cell", len),
    "cell>byte": build_word("cell", "bytes", lambda value: value.to_bytes(1, "big")),
    "cell>le-bytes": build_word("cell cell", "bytes", unsigned_le_bytes),
    "byte>cell": build_word("bytes", "cell", unsigned_byte),
    "bytes>u64-le": build_word("bytes", "cell", unsigned_le_cell),
    "bytes-empty": build_word("", "bytes", bytes),
    "bytes-slice": build_word("bytes cell cell", "bytes", bytes_slice),
    "bytes-index": build_word("bytes cell", "cell", lambda data, index: bytes_slice(data, index, 1)[0]),
    "bytes-find": build_word("bytes cell", "cell", lambda data, value: data.find(bytes([value]))),
    "bytes-repeat": build_word("bytes cell", "bytes", repeat_bytes),
    "/": build_word("cell cell", "cell", cell_quotient),
    "mod": build_word("cell cell", "cell", cell_remainder),
    "lshift": build_word("cell cell", "cell", shift_cell),
    "rshift": build_word("cell cell", "cell", lambda value, count: shift_cell(value, count, right=True)),
    "and": build_word("cell cell", "cell", and_),
    "or": build_word("cell cell", "cell", or_),
    "xor": build_word("cell cell", "cell", xor),
    "invert": build_word("cell", "cell", lambda value: ~value),
    "<=": build_word("cell cell", "cell", lambda left, right: -int(left <= right)),
    ">=": build_word("cell cell", "cell", lambda left, right: -int(left >= right)),
}


class ScriptBuilder(SourceCompiler):
    def __init__(self, source, *, source_path=None, vocabulary=None, bindings=None, optimize=False, formula_passes=None,
                 experimental_rules=(), trace_formulas=False):
        if optimize and formula_passes is not None:
            raise ValueError("choose automatic formula optimization or explicit passes")
        self.optimize = optimize
        self.formula_passes = None if formula_passes is None else validate_formula_passes(formula_passes)
        if experimental_rules and formula_passes is None:
            raise ValueError("ordered rules require an explicit terminal pass plan")
        self.experimental_rules = tuple(experimental_rules)
        self.formula_snapshots = {} if trace_formulas else None
        self.formula_stack_plans = {} if trace_formulas else None
        self.formulas = {}
        self.formula_ir = {}
        profile_words = {"bsv-optimize?": build_word("", "cell", lambda: -int(bool(self.optimize)))}
        super().__init__(source, vocabulary=SCRIPT_WORDS | profile_words | (vocabulary or {}), backend=WALLET_BACKEND,
                         source_path=source_path, bindings=bindings)

    @classmethod
    def from_file(cls, path, **options):
        path = Path(path)
        return cls(path.read_text(encoding="utf-8"), source_path=path, **options)

    def declaration(self, token):
        if token.name == "assertion-graph:":
            name = named_token(self.tokens, token, "assertion graph name")
            if name.name.startswith("bsv-") or name.name in self.words:
                raise name.error(f"invalid or duplicate assertion graph {name.text!r}")
            fragments = {}

            def emit_fragment(word):
                if word.name not in fragments:
                    definition = self.words.get(word.name)
                    if definition is None or (definition.takes, definition.gives) != (("script",), ("script",)):
                        raise word.error("a graph fragment must be a declared ( script -- script ) word")
                    if not isinstance(definition, Word):
                        definition = Word(("script",), ("script",), (Located(definition, word),), "build")
                    (fragments[word.name],) = evaluate(definition, b"")
                return fragments[word.name]

            code = read_assertion_graph(self.tokens, name, emit_fragment)
            self._register_script(name, code)
            return
        if token.name != "formula:":
            super().declaration(token)
            return
        name, formula = read_formula(self.tokens, token, self.ranges)
        if name.name.startswith("bsv-") or name.name in self.words:
            raise name.error(f"invalid or duplicate formula name {name.text!r}")
        compiled = compile_formula(formula, optimize=self.optimize, passes=self.formula_passes,
                                   rules=self.experimental_rules, trace=self.formula_snapshots is not None)
        if compiled.snapshots is not None:
            self.formula_snapshots[name.name] = compiled.snapshots
        if compiled.stack_plan is not None:
            self.formula_stack_plans[name.name] = compiled.stack_plan
        self._register_script(name, compiled.code)
        self.formulas[name.name] = compiled.report
        self.formula_ir[name.name] = compiled.formula

    def _register_script(self, name, code):
        append = build_word("script", "script", lambda prefix: prefix + code)
        self.words[name.name] = Word(("script",), ("script",), (Located(append, name),), "build", name=name.name)
        self.definitions[name.name] = name

    def emit(self, entry, *args, build_call=None):
        word = self.words.get(entry.casefold())
        if not isinstance(word, Word) or word.gives != ("script",):
            raise CompileError(f"{entry} must produce one Script")
        result, = evaluate(word, *args, build_call=build_call)
        return result


def main(argv=None):
    """Compile a Forth Script constructor without a project backend."""
    import argparse
    from hashlib import sha256
    import json

    parser = argparse.ArgumentParser(prog="4thgraph script-build", description=main.__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--entry", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bind-bytes-file", action="append", default=[], metavar="NAME=PATH",
                        help="bind a declared byte parameter from a file; repeat for each parameter")
    args = parser.parse_args(argv)
    try:
        bindings = {}
        for binding in args.bind_bytes_file:
            name, separator, filename = binding.partition("=")
            if not name or not separator or not filename:
                raise CompileError("--bind-bytes-file requires NAME=PATH")
            name = name.casefold()
            if name in bindings:
                raise CompileError(f"duplicate byte binding {name!r}")
            bindings[name] = Path(filename).read_bytes()
        script = ScriptBuilder.from_file(args.source, bindings=bindings).emit(args.entry)
        args.output.write_bytes(script)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({"script_bytes": len(script), "script_sha256": sha256(script).hexdigest()}))
