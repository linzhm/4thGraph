"""Build and inspect ordinary Forth words and Script constructors."""

from dataclasses import asdict, dataclass, field
from hashlib import sha256
from pathlib import Path

from fourthgraph import PROJECT_VERSION
from fourthgraph.compiler.lowering import BASELINE, OPTIMIZATIONS, compile_word
from fourthgraph.compiler.ranges import NUMERIC_TYPES
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.source import PROJECT_NAME, CompileError, SourceCompiler, Word, require_script
from fourthgraph.stdlib import describe_export

REQUEST_SCHEMA = "4thgraph.build-request/1"
BUILD_SCHEMA = "4thgraph.build/1"
INSPECT_SCHEMA = "4thgraph.inspect/1"
KINDS = ("word", "script-builder", "wasm")
WORD_OPTIONS = {"optimize", "assume_input_ranges"}
BUILDER_OPTIONS = {"optimize", "passes", "rules", "trace"}
WASM_OPTIONS = {"script_templates", "strip_wasm_names"}
BUILD_OPTIONS = {"word": WORD_OPTIONS, "script-builder": BUILDER_OPTIONS, "wasm": WASM_OPTIONS}


def decode_bindings(bindings):
    result = {}
    for name, hexadecimal in bindings:
        if not isinstance(name, str) or not name or not isinstance(hexadecimal, str):
            raise ValueError("byte bindings require names and hex strings")
        name = name.casefold()
        if name in result:
            raise ValueError(f"duplicate byte binding {name!r}")
        try:
            result[name] = bytes.fromhex(hexadecimal)
        except ValueError as error:
            raise ValueError(f"byte binding {name!r} requires hexadecimal byte pairs") from error
    return result


@dataclass(frozen=True)
class BuildRequest:
    source: Path
    entry: str | None = None
    kind: str = "word"
    bindings: dict[str, bytes] = field(default_factory=dict)
    options: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"unknown build kind {self.kind!r}")
        if self.entry is not None and (not isinstance(self.entry, str) or not self.entry.strip()):
            raise ValueError("entry must be a nonempty Forth word name")
        allowed = BUILD_OPTIONS[self.kind]
        if not isinstance(self.options, dict) or self.options.keys() - allowed:
            raise ValueError(f"unknown options for {self.kind} builds")
        flags = {
            "word": ("assume_input_ranges",),
            "script-builder": ("optimize", "trace"),
            "wasm": ("strip_wasm_names",),
        }[self.kind]
        for flag in flags:
            if flag in self.options and type(self.options[flag]) is not bool:
                raise ValueError(f"{flag} must be boolean")
        if self.kind == "word":
            if self.options.get("optimize", BASELINE) not in OPTIMIZATIONS:
                raise ValueError("unknown word optimization profile")
        elif self.kind == "script-builder":
            for option in ("passes", "rules"):
                if option in self.options:
                    names = self.options[option]
                    if not isinstance(names, (list, tuple)) or any(not isinstance(name, str) for name in names):
                        raise ValueError(f"{option} must be an array of names")
        elif "script_templates" in self.options:
            from fourthgraph.compiler.wasm import read_script_templates
            read_script_templates(self.options["script_templates"])
        if not isinstance(self.bindings, dict) or any(
                not isinstance(name, str) or not isinstance(value, bytes) for name, value in self.bindings.items()):
            raise ValueError("bindings must map names to bytes")
        if self.kind == "wasm" and self.bindings:
            raise ValueError("WASM builds take input buffers at runtime")

    @classmethod
    def read(cls, document, *, directory):
        fields = {"schema", "source", "entry", "kind", "bindings", "options"}
        if not isinstance(document, dict) or document.keys() - fields or document.get("schema") != REQUEST_SCHEMA:
            raise ValueError(f"expected a {REQUEST_SCHEMA} request")
        source = document.get("source")
        bindings = document.get("bindings", {})
        if not isinstance(source, str) or not source.strip() or not isinstance(bindings, dict):
            raise ValueError("source must name a file and bindings must map names to hex")
        kind = document.get("kind", "word")
        options = document.get("options", {})
        if kind == "wasm" and isinstance(options, dict) and "script_templates" in options:
            from fourthgraph.compiler.wasm import read_script_templates
            options = {**options,
                       "script_templates": read_script_templates(options["script_templates"], directory=directory)}
        return cls(directory / source, entry=document.get("entry"), kind=kind,
                   bindings=decode_bindings(bindings.items()), options=options)


def _load(request, *, vocabulary=None):
    source = request.source.read_bytes()
    options = {"source_path": request.source, "bindings": request.bindings}
    if request.kind == "word":
        frontend = SourceCompiler(source.decode(), **options)
    else:
        flags = request.options
        frontend = ScriptBuilder(source.decode(), **options, vocabulary=vocabulary, optimize=flags.get("optimize", False),
                                 formula_passes=flags.get("passes"), experimental_rules=flags.get("rules", ()),
                                 trace_formulas=flags.get("trace", False))
    return source, frontend


def word_artifact(source, entry, *, optimize=BASELINE, assume_input_ranges=False):
    """Emit the metadata used by the original typed-word CLI entry."""
    word = source.words.get(entry.casefold())
    if word is None:
        raise CompileError(f"undefined entry word {entry!r}")
    compiled = compile_word(word, optimize, spend_entry=True, check_input_ranges=not assume_input_ranges)
    result = {"project": PROJECT_NAME, "compiler_version": PROJECT_VERSION, "schema_version": 1,
              "entry": word.name, "takes": word.takes, "gives": word.gives,
              "enabled_optional_wordsets": source.optional_wordsets, "optimization": optimize,
              "script_hex": compiled.script.hex(), **compiled.describe()}
    if source.library_imports:
        result["libraries"] = tuple(map(asdict, source.library_imports))
    if entry.casefold() in source.imported_words:
        result["library_export"] = describe_export(*source.imported_words[entry.casefold()])
    if word.ranges:
        result["ranges"] = {item.name: {"base": item.base, "lower": item.lower, "upper_exclusive": item.upper}
                            for item in word.ranges}
    if any(slot.kind in NUMERIC_TYPES for slot in word.slots(word.takes)):
        result["input_range_checks"] = "assumed" if assume_input_ranges else "emitted"
    return result


def artifact_result(script):
    return {"script_hex": script.hex(), "script_bytes": len(script), "script_sha256": sha256(script).hexdigest()}


def inspect(request):
    if request.kind == "wasm":
        from fourthgraph.compiler.wasm import WasmSource
        frontend = WasmSource(request.source)
        return {"schema": INSPECT_SCHEMA, "status": "passed", "kind": request.kind,
                "compiler_version": PROJECT_VERSION, "source_sha256": frontend.files[frontend.root],
                "entries": frontend.entries(request.entry)}
    source, frontend = _load(request)
    entries = []
    for name, at in sorted(frontend.definitions.items()):
        word = frontend.words[name]
        if not isinstance(word, Word):
            continue
        if request.kind == "word":
            try:
                require_script(word)
            except CompileError:
                continue
        elif (word.takes, word.gives) != ((), ("script",)):
            continue
        entries.append({"name": name, "takes": word.takes, "gives": word.gives,
                        "source": {"module": at.module, "line": at.line, "column": at.column}})
    return {"schema": INSPECT_SCHEMA, "status": "passed", "kind": request.kind,
            "compiler_version": PROJECT_VERSION, "source_sha256": sha256(source).hexdigest(),
            "entries": entries, "bindings": frontend.byte_parameters, "libraries": tuple(map(asdict, frontend.library_imports))}


def build(request, *, linked_verifier=None, output=None):
    if linked_verifier is not None and request.kind != "script-builder":
        raise ValueError("linked verifier requires a script-builder build")
    if request.kind == "wasm":
        from fourthgraph.compiler.wasm import build_package
        if output is None:
            raise ValueError("WASM builds require an output directory")
        return {"schema": BUILD_SCHEMA, "status": "passed", "kind": request.kind, "compiler_version": PROJECT_VERSION,
                "package": build_package(request.source, request.entry, output,
                                         script_templates=request.options.get("script_templates"),
                                         strip_wasm_names=request.options.get("strip_wasm_names", False))}
    if output is not None:
        raise ValueError("--output is for WASM builds")
    if request.entry is None:
        raise ValueError("build requires an entry")
    vocabulary = None
    if linked_verifier is not None:
        from fourthgraph.compiler.script.builder import build_word
        vocabulary = {"bsv-groth16-verify": build_word("script", "script", linked_verifier.append)}
    source, frontend = _load(request, vocabulary=vocabulary)
    entry = request.entry.casefold()
    if request.kind == "word":
        details = word_artifact(frontend, entry, **request.options)
        script = bytes.fromhex(details.pop("script_hex"))
        details.pop("script_bytes")
    else:
        script = frontend.emit(entry)
        if linked_verifier is not None and not linked_verifier.in_script(script):
            raise ValueError("configured Groth16 verifier is not present in emitted Script")
        details = {"formula_lowering": frontend.formulas}
        if linked_verifier is not None:
            details["linked_groth16"] = linked_verifier.describe()
        if frontend.formula_snapshots is not None:
            details["trace"] = {"formula_snapshots": frontend.formula_snapshots,
                                "target_stack_plans": frontend.formula_stack_plans}
    return {"schema": BUILD_SCHEMA, "status": "passed", "kind": request.kind, "entry": entry,
            "compiler_version": PROJECT_VERSION, "source_sha256": sha256(source).hexdigest(),
            "libraries": tuple(map(asdict, frontend.library_imports)), "artifact": artifact_result(script),
            "details": details}
