"""Lower 64-bit Forth cells and structured control to standalone WebAssembly."""

from dataclasses import dataclass
from hashlib import sha256
import json
from os.path import relpath
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from fourthgraph.bsv.script_template import TemplateArtifact, dump_artifact, reserved_slot_offsets
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.source import CompileError, Tokens
from fourthgraph.compiler.wasm_binary import strip_name_section
from fourthgraph.compiler.wordsets import cell_literal


PAGE_BYTES = 65536
CELL_BYTES = 8
MODULE_ABI = "4thgraph.forth-wasm-abi/1"

_BINARY = {
    "+": "add", "-": "sub", "*": "mul", "/": "div_s", "mod": "rem_s",
    "and": "and", "or": "or", "xor": "xor", "lshift": "shl", "rshift": "shr_u",
}
_COMPARE = {
    "=": "eq", "<>": "ne", "<": "lt_s", ">": "gt_s", "<=": "le_s", ">=": "ge_s",
    "u<": "lt_u", "u>": "gt_u", "u<=": "le_u", "u>=": "ge_u",
}
_UNARY = {
    "1+": "(i64.add {0} (i64.const 1))", "1-": "(i64.sub {0} (i64.const 1))",
    "2*": "(i64.shl {0} (i64.const 1))", "2/": "(i64.shr_s {0} (i64.const 1))",
    "cell+": "(i64.add {0} (i64.const 8))", "cells": "(i64.shl {0} (i64.const 3))",
    "chars": "{0}", "char+": "(i64.add {0} (i64.const 1))",
    "negate": "(i64.sub (i64.const 0) {0})", "invert": "(i64.xor {0} (i64.const -1))",
    "abs": "(select (i64.sub (i64.const 0) {0}) {0} (i64.lt_s {0} (i64.const 0)))",
    "0=": "(i64.extend_i32_s (i32.sub (i32.const 0) (i64.eqz {0})))",
    "0<>": "(i64.extend_i32_s (i32.sub (i32.const 0) (i64.ne {0} (i64.const 0))))",
    "0<": "(i64.extend_i32_s (i32.sub (i32.const 0) (i64.lt_s {0} (i64.const 0))))",
    "0>": "(i64.extend_i32_s (i32.sub (i32.const 0) (i64.gt_s {0} (i64.const 0))))",
    "@": "(i64.load (call $address {0}))", "c@": "(i64.load8_u (call $address {0}))",
}
_SHUFFLE = {
    "drop": (1, ()), "2drop": (2, ()), "dup": (1, (0, 0)), "2dup": (2, (0, 1, 0, 1)),
    "swap": (2, (1, 0)), "over": (2, (0, 1, 0)), "nip": (2, (1,)), "tuck": (2, (1, 0, 1)),
    "rot": (3, (1, 2, 0)), "-rot": (3, (2, 0, 1)), "2swap": (4, (2, 3, 0, 1)),
    "2over": (4, (0, 1, 2, 3, 0, 1)),
}
_EFFECTS = {
    "!": (2, "(i64.store (call $address {1}) {0})"),
    "c!": (2, "(i64.store8 (call $address {1}) {0})"),
    "erase": (2, "(memory.fill (call $address {0}) (i32.const 0) (call $address {1}))"),
    "fill": (3, "(memory.fill (call $address {0}) (i32.wrap_i64 {2}) (call $address {1}))"),
    "move": (3, "(memory.copy (call $address {1}) (call $address {0}) (call $address {2}))"),
}
_CONTROL = frozenset({
    ":", ";", "{", "}", "to", "if", "else", "then", "begin", "while", "repeat", "until",
    "again", "do", "?do", "loop", "i", "j", "exit", "require", "create", "constant", "export",
})
_RESERVED = (
    _CONTROL | _BINARY.keys() | _COMPARE.keys() | _UNARY.keys() | _SHUFFLE.keys() | _EFFECTS.keys()
    | {"memory", "input-base", "memory-size", "true", "false", "min", "max"}
)


def _number(at):
    try:
        literal = cell_literal(at.text)
    except ValueError as error:
        raise at.error(str(error)) from error
    return literal.value if literal is not None else None


def _take(tokens, at, description):
    token = next(tokens, None)
    if token is None:
        raise at.error(f"expected {description}")
    return token


@dataclass(frozen=True)
class _Word:
    at: object
    inputs: tuple
    outputs: tuple
    body: tuple
    index: int

    @property
    def label(self):
        return f"$word{self.index}"


class WasmSource:
    """Read the source using the shared Forth lexer and resolve local modules."""

    def __init__(self, source):
        self.root = Path(source).resolve(strict=True)
        self.files = {}
        self.active = []
        self.words = {}
        self.exports = {}
        self.constants = {"true": -1, "false": 0}
        self.data = []
        self.next_address = CELL_BYTES
        self._read(self.root)
        self.input_base = (self.next_address + CELL_BYTES - 1) // CELL_BYTES * CELL_BYTES
        self.constants["input-base"] = self.input_base
        self.pages = self.input_base // PAGE_BYTES + 1
        for name, at in self.exports.items():
            if name not in self.words:
                raise at.error(f"undefined export {at.text!r}")

    def _declare(self, tokens, at):
        name = _take(tokens, at, "a declaration name")
        if name.name in _RESERVED or name.name in self.words or name.name in self.constants or _number(name) is not None:
            raise name.error(f"invalid or duplicate declaration {name.text!r}")
        return name

    def _word(self, tokens, at):
        name = self._declare(tokens, at)
        effect = tokens.stack_effect()
        if effect is None or effect.count("--") != 1:
            raise name.error("WASM words require a ( inputs -- outputs ) stack effect")
        separator = effect.index("--")
        inputs, outputs = tuple(effect[:separator]), tuple(effect[separator + 1:])
        body = []
        for token in tokens:
            if token.name == ";":
                word = _Word(name, inputs, outputs, tuple(body), len(self.words))
                self.words[name.name] = word
                return
            body.append(token)
        raise name.error("unterminated Forth definition")

    def _storage(self, tokens, at):
        name = self._declare(tokens, at)
        address = (self.next_address + CELL_BYTES - 1) // CELL_BYTES * CELL_BYTES
        initialized = bytearray()
        extra = 0
        following_constant = None
        while (value := tokens.peek()) is not None:
            number = _number(value)
            if number is None:
                break
            next(tokens)
            action = _take(tokens, value, "allot or ,")
            if action.name == ",":
                initialized.extend(number.to_bytes(CELL_BYTES, "little", signed=True))
            elif action.name == "allot" and number >= 0:
                extra = number
                break
            elif action.name == "constant":
                following_constant = action, number
                break
            else:
                raise action.error("use a nonnegative byte count with allot or a cell literal with ,")
        cursor = address + len(initialized) + extra
        if cursor == address:
            raise name.error("create requires nonempty static storage")
        if cursor > (1 << 32) - PAGE_BYTES:
            raise name.error("static storage exceeds WebAssembly linear memory")
        if initialized:
            self.data.append((address, bytes(initialized)))
        self.constants[name.name] = address
        self.next_address = cursor
        if following_constant is not None:
            self._constant(tokens, *following_constant)

    def _constant(self, tokens, at, value):
        name = self._declare(tokens, at)
        self.constants[name.name] = value

    def _read(self, path):
        if path in self.active:
            raise CompileError(f"REQUIRE cycle involving {path.name}")
        if path in self.files:
            return
        raw = path.read_bytes()
        try:
            source = raw.decode("utf-8")
        except UnicodeError as error:
            raise CompileError(f"{path.name}: source must be UTF-8") from error
        self.files[path] = sha256(raw).hexdigest()
        self.active.append(path)
        try:
            tokens = Tokens(source, path.relative_to(self.root.parent).as_posix())
            for token in tokens:
                self._read_declaration(path, tokens, token)
        finally:
            self.active.pop()

    def _read_declaration(self, path, tokens, token):
        if token.name == "require":
            filename = tokens.filename(token)
            included = (path.parent / filename).resolve()
            if not included.is_relative_to(self.root.parent) or included.suffix.lower() != ".fth":
                raise token.error("REQUIRE must name a local .fth module within the source directory")
            try:
                self._read(included)
            except OSError as error:
                raise token.error(f"could not read required file {filename!r}: {error}") from error
        elif token.name == ":":
            self._word(tokens, token)
        elif token.name == "create":
            self._storage(tokens, token)
        elif token.name == "export":
            name = _take(tokens, token, "an export name")
            if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9.?!-]*", name.text) or name.name in self.exports:
                raise name.error(f"invalid or duplicate WASM export {name.text!r}")
            self.exports[name.name] = name
        elif (value := _number(token)) is not None:
            action = _take(tokens, token, "constant")
            if action.name != "constant":
                raise action.error("expected constant after a top-level cell literal")
            self._constant(tokens, action, value)
        else:
            raise token.error(f"unsupported WASM declaration {token.text!r}")

    def entries(self, entry=None):
        names = tuple(self.exports) if entry is None else (entry.casefold(),)
        if not names:
            raise CompileError("declare an export or select a WASM entry")
        if any(name not in self.words for name in names):
            raise CompileError(f"undefined WASM entry {entry!r}")
        if any(not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9.?!-]*", name) for name in names):
            raise CompileError(f"invalid WASM entry name {entry!r}")
        return [{"name": name, "inputs": list(self.words[name].inputs), "outputs": list(self.words[name].outputs)}
                for name in names]

    def wat(self, entries):
        definitions = [_Lowerer(self, word).emit() for word in self.words.values()]
        exports = [f'(export "{entry["name"]}" (func {self.words[entry["name"]].label}))' for entry in entries]
        data = [f'(data (i32.const {addr}) "' + "".join(f"\\{byte:02x}" for byte in raw) + '")'
                for addr, raw in self.data]
        address = """
(func $address (param $value i64) (result i32)
    (if (i64.ge_u (local.get $value) (i64.const 4294967296)) (then unreachable))
    (i32.wrap_i64 (local.get $value)))
"""
        memory = f'(memory (export "memory") {self.pages})'
        return "\n".join(["(module", memory, address, *definitions, *exports, *data, ")"])


class _Lowerer:
    def __init__(self, source, word):
        self.source = source
        self.word = word
        self.depth = len(word.inputs)
        self.stack_slots = self.depth
        self.code = []
        self.locals = {}
        self.next_loop = 0
        self.loops = []
        self.loop_locals = []
        self.body = iter(word.body)

    def emit(self):
        self.code.extend(f"(local.set $s{i} (local.get $arg{i}))" for i in range(self.depth))
        self._sequence(self.word.at)
        if self.depth is None:
            self.code.append("unreachable")
        else:
            self._return(self.word.at)
        arguments = [f"(param $arg{i} i64)" for i in range(len(self.word.inputs))]
        result = ["(result " + " ".join(["i64"] * len(self.word.outputs)) + ")"] if self.word.outputs else []
        local_names = [*(f"$s{i}" for i in range(self.stack_slots)), *self.locals.values(), *self.loop_locals]
        declarations = [f"(local {name} i64)" for name in local_names]
        return "\n".join([f"(func {self.word.label} " + " ".join(arguments + result), *declarations, *self.code, ")"])

    def _pop(self, count, at):
        if count > self.depth:
            raise at.error("Forth stack underflow")
        self.depth -= count
        return [f"(local.get $s{i})" for i in range(self.depth, self.depth + count)]

    def _push(self, value):
        self.code.append(f"(local.set $s{self.depth} {value})")
        self.depth += 1
        self.stack_slots = max(self.depth, self.stack_slots)

    def _return(self, at):
        if self.depth != len(self.word.outputs):
            raise at.error(f"{self.word.at.text} must leave {len(self.word.outputs)} values, found {self.depth}")
        self.code.append("(return " + " ".join(self._pop(self.depth, at)) + ")")
        self.depth = None

    def _locals(self, at):
        if self.locals or at != self.word.body[0]:
            raise at.error("put one locals declaration at the start of the definition")
        arguments, variables = [], []
        names = arguments
        for token in self.body:
            if token.name in ("--", "}"):
                if token.name == "--":
                    for token in self.body:
                        if token.name == "}":
                            break
                    else:
                        raise at.error("unterminated locals declaration")
                break
            if token.name == "|" and names is arguments:
                names = variables
                continue
            if token.name in _RESERVED or token.name in self.locals or _number(token) is not None:
                raise token.error(f"invalid or duplicate local {token.text!r}")
            label = f"$local{len(self.locals)}"
            names.append(label)
            self.locals[token.name] = label
        else:
            raise at.error("unterminated locals declaration")
        for label, value in zip(arguments, self._pop(len(arguments), at)):
            self.code.append(f"(local.set {label} {value})")

    def _sequence(self, start, stops=()):
        for token in self.body:
            if token.name in stops:
                return token
            if self.depth is None:
                raise token.error("unreachable Forth instruction")
            self._instruction(token)
        if stops:
            raise start.error(f"expected {' or '.join(stops)}")
        return None

    def _condition(self, at):
        if self.depth is None:
            raise at.error("unreachable Forth condition")
        flag, = self._pop(1, at)
        return f"(i64.ne {flag} (i64.const 0))"

    def _if(self, at):
        self.code.extend((self._condition(at), "if"))
        initial = self.depth
        stop = self._sequence(at, ("else", "then"))
        yes = self.depth
        self.depth = initial
        if stop.name == "else":
            self.code.append("else")
            self._sequence(at, ("then",))
        self.code.append("end")
        if yes is not None and self.depth is not None and yes != self.depth:
            raise at.error("IF branches must leave the same stack depth")
        if self.depth is None:
            self.depth = yes

    def _new_loop(self):
        label = self.next_loop
        self.next_loop += 1
        self.code.extend((f"block $end{label}", f"loop $loop{label}"))
        return label

    def _same_depth(self, at, depth):
        if self.depth is not None and self.depth != depth:
            raise at.error("loop body must preserve the starting stack depth")

    def _begin(self, at):
        label = self._new_loop()
        initial = self.depth
        stop = self._sequence(at, ("while", "until", "again"))
        if stop.name == "while":
            self.code.append(f"(br_if $end{label} (i32.eqz {self._condition(stop)}))")
            after = self.depth
            self._sequence(at, ("repeat",))
            self._same_depth(at, initial)
            self.code.append(f"br $loop{label}")
            self.depth = after
        elif stop.name == "until":
            self.code.append(f"(br_if $loop{label} (i32.eqz {self._condition(stop)}))")
            self._same_depth(at, initial)
        else:
            self._same_depth(at, initial)
            self.code.append(f"br $loop{label}")
            self.depth = None
        self.code.extend(("end", "end"))

    def _do(self, at):
        limit, index = self._pop(2, at)
        label = self.next_loop
        index_name, limit_name = f"$index{label}", f"$limit{label}"
        self.loop_locals.extend((index_name, limit_name))
        self.code.extend((f"(local.set {index_name} {index})", f"(local.set {limit_name} {limit})"))
        self._new_loop()
        current, end = f"(local.get {index_name})", f"(local.get {limit_name})"
        if at.name == "?do":
            self.code.append(f"(br_if $end{label} (i64.eq {current} {end}))")
        initial = self.depth
        self.loops.append(current)
        self._sequence(at, ("loop",))
        self.loops.pop()
        self._same_depth(at, initial)
        self.code.extend((f"(local.set {index_name} (i64.add {current} (i64.const 1)))",
                          f"(br_if $loop{label} (i64.ne {current} {end}))", "end", "end"))
        if at.name == "?do":
            self.depth = initial

    def _shuffle(self, at):
        count, order = _SHUFFLE[at.name]
        base = self.depth - count
        if base < 0:
            raise at.error("Forth stack underflow")
        moves = [(destination, source) for destination, source in enumerate(order) if destination != source]
        # Read the original values before writing any overlapping slots.
        self.code.extend(f"local.get $s{base + source}" for _, source in moves)
        self.code.extend(f"local.set $s{base + destination}" for destination, _ in reversed(moves))
        self.depth = base + len(order)
        self.stack_slots = max(self.depth, self.stack_slots)

    def _call(self, at, word):
        arguments = self._pop(len(word.inputs), at)
        self.code.append(f"(call {word.label} " + " ".join(arguments) + ")")
        for i in reversed(range(self.depth, self.depth + len(word.outputs))):
            self.code.append(f"local.set $s{i}")
        self.depth += len(word.outputs)
        self.stack_slots = max(self.depth, self.stack_slots)

    def _instruction(self, at):
        name = at.name
        if name == "{":
            self._locals(at)
        elif name == "to":
            local = _take(self.body, at, "a local name")
            if local.name not in self.locals:
                raise local.error(f"unknown local {local.text!r}")
            value, = self._pop(1, at)
            self.code.append(f"(local.set {self.locals[local.name]} {value})")
        elif name == "if":
            self._if(at)
        elif name == "begin":
            self._begin(at)
        elif name in ("do", "?do"):
            self._do(at)
        elif name in ("i", "j"):
            index = 1 if name == "i" else 2
            if len(self.loops) < index:
                raise at.error(f"{name} requires an enclosing counted loop")
            self._push(self.loops[-index])
        elif name == "exit":
            self._return(at)
        elif name in self.locals:
            self._push(f"(local.get {self.locals[name]})")
        elif name == "memory-size":
            self._push("(i64.shl (i64.extend_i32_u (memory.size)) (i64.const 16))")
        elif name in _BINARY or name in _COMPARE:
            left, right = self._pop(2, at)
            if name in _BINARY:
                self._push(f"(i64.{_BINARY[name]} {left} {right})")
            else:
                self._push(f"(i64.extend_i32_s (i32.sub (i32.const 0) (i64.{_COMPARE[name]} {left} {right})))")
        elif name in ("min", "max"):
            left, right = self._pop(2, at)
            op = "lt_s" if name == "min" else "gt_s"
            self._push(f"(select {left} {right} (i64.{op} {left} {right}))")
        elif name in _UNARY:
            self._push(_UNARY[name].format(*self._pop(1, at)))
        elif name in _EFFECTS:
            count, instruction = _EFFECTS[name]
            self.code.append(instruction.format(*self._pop(count, at)))
        elif name in _SHUFFLE:
            self._shuffle(at)
        elif name in self.source.words:
            self._call(at, self.source.words[name])
        else:
            value = self.source.constants.get(name)
            if value is None:
                value = _number(at)
            if value is None:
                raise at.error(f"unknown WASM word {at.text!r}")
            self._push(f"(i64.const {value})")


def _json_bytes(document):
    return (json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def read_script_templates(entries, *, directory=None):
    if not isinstance(entries, list):
        raise ValueError("script_templates must be an array")
    result = []
    names = set()
    required = {"name", "source", "entry"}
    allowed = required | {"storage_tag"}
    for entry in entries:
        if (not isinstance(entry, dict) or not required <= entry.keys() <= allowed
                or any(not isinstance(entry[key], str) or not entry[key].strip() for key in required)):
            raise ValueError("each script template requires a name, source path, and entry word")
        name = entry["name"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name) or name.casefold() in names:
            raise ValueError(f"invalid or duplicate script template name {name!r}")
        if "storage_tag" in entry:
            tag = entry["storage_tag"]
            if not isinstance(tag, str) or len(tag) != 8 or not tag.isascii():
                raise ValueError("script template storage_tag must be exactly 8 ASCII bytes")
        names.add(name.casefold())
        path = entry["source"] if directory is None else str(directory / entry["source"])
        result.append({**entry, "source": path})
    return result


def _build_templates(specifications, directory):
    sources = {}
    artifacts = {}
    metadata = {}
    for specification in specifications:
        path = Path(specification["source"]).resolve(strict=True)
        if path not in sources:
            source = path.read_bytes()
            sources[path] = ScriptBuilder(source.decode("utf-8"), source_path=path), sha256(source).hexdigest()
        builder, source_digest = sources[path]
        entry = specification["entry"].casefold()
        script = builder.emit(entry)
        name = specification["name"]
        script_name = f"{name}.script"
        slots_name = f"{name}.slots.json"
        offsets = reserved_slot_offsets(script)
        artifacts[script_name] = script
        artifacts[slots_name] = _json_bytes({
            "schema": "4thgraph.script-template-slots/1", "script_sha256": sha256(script).hexdigest(),
            "offsets": offsets,
        })
        metadata[name] = {
            "source": Path(relpath(path, directory)).as_posix(), "source_sha256": source_digest,
            "includes": builder.source_imports, "entry": entry, "script": script_name, "slots": slots_name,
        }
        if "storage_tag" in specification:
            storage_tag = specification["storage_tag"]
            tag_bytes = storage_tag.encode("ascii")
            compressed_name = f"{name}.zlib"
            artifacts[compressed_name] = dump_artifact(script, offsets, storage_tag=tag_bytes)
            metadata[name].update(compressed=compressed_name, storage_tag=storage_tag,
                                  template_sha256=TemplateArtifact(script, offsets, tag_bytes).template_hash)
    return artifacts, metadata


def build_package(source, entry, output, *, script_templates=None, strip_wasm_names=False):
    """Emit the executable, ABI, and optional Script templates in one atomic build."""
    if type(strip_wasm_names) is not bool:
        raise ValueError("strip_wasm_names must be boolean")
    specifications = () if script_templates is None else read_script_templates(script_templates)
    try:
        import wasmtime
    except ImportError as error:
        raise CompileError("WASM builds require Python wasmtime (tools/requirements-linear-wasm.txt)") from error

    requested = Path(output)
    if requested.is_symlink():
        raise CompileError("WASM output directory must not be a symlink")
    destination = requested.resolve()
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise CompileError("WASM output directory must be new or empty")

    frontend = WasmSource(source)
    entries = frontend.entries(entry)
    try:
        wasm = bytes(wasmtime.wat2wasm(frontend.wat(entries)))
        if strip_wasm_names:
            try:
                wasm = strip_name_section(wasm)
            except ValueError as error:
                raise CompileError(f"invalid WebAssembly lowering: {error}") from error
        wasmtime.Module.validate(wasmtime.Engine(), wasm)
    except (wasmtime.WasmtimeError, RecursionError) as error:
        raise CompileError(f"invalid WebAssembly lowering: {error}") from error

    abi = {
        "schema": MODULE_ABI,
        "cell": {"type": "i64", "bytes": CELL_BYTES, "byte_order": "little", "true": -1, "false": 0},
        "memory": {"export": "memory", "input_base": frontend.input_base, "initial_bytes": frontend.pages * PAGE_BYTES},
        "exports": entries,
    }
    artifacts, templates = _build_templates(specifications, frontend.root.parent)
    files = {"contract.wasm": wasm, "abi.json": _json_bytes(abi), **artifacts}
    manifest = {
        "schema": "4thgraph.forth-wasm-package/1",
        "sources": {path.relative_to(frontend.root.parent).as_posix(): digest for path, digest in frontend.files.items()},
        "artifacts": {name: {"bytes": len(raw), "sha256": sha256(raw).hexdigest()} for name, raw in files.items()},
    }
    if templates:
        manifest["script_templates"] = templates
    if strip_wasm_names:
        manifest["wasm_options"] = {"strip_names": True}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="forth-wasm-", dir=destination.parent) as directory:
        stage = Path(directory)
        for name, raw in files.items():
            (stage / name).write_bytes(raw)
        (stage / "manifest.json").write_bytes(_json_bytes(manifest))
        stage.rename(destination)
    return {"output": str(destination), **manifest}
