"""Statically read the small contract-composition subset of Forth.

The parser never executes Forth host code.  It accepts ordinary colon
business words with stack-effect comments and the documented, declarative
4G builder words.  Contract ports describe obligations, not authenticated
transactions or authorization.  A transaction backend must enforce those.
"""

from dataclasses import dataclass
from hashlib import sha256
from importlib.resources import files
from pathlib import Path

from fourthgraph.compiler.source import CONTROL, CompileError, SourceCompiler, Token, Tokens, Word
from fourthgraph.compiler.forth_lex import _tokens


@dataclass(frozen=True)
class SourceLocation:
    line: int
    column: int
    module: str | None = None


@dataclass(frozen=True)
class Port:
    name: str
    type: str
    place: str
    visibility: str


@dataclass(frozen=True)
class Contract:
    name: str
    word: Word
    word_source: SourceLocation
    inputs: tuple[Port, ...]
    outputs: tuple[Port, ...]
    authorizers: tuple[str, ...]
    accept_flag: bool
    source_sha256: str
    allow_split: bool = False
    dependency_sha256: str | None = None


# Pinned to the audited bundled Forth implementation. Update only after its
# semantics are checked against this static adapter and the host Forth tests.
CONTRACT_LIBRARY_SHA256 = "2280132a769a522410a3791239b20d7b8e6fd3ea268dd8589b72ba58c5bde6f0"


@dataclass(frozen=True)
class LinearStage:
    """One top-level call, preserving its resolved word and call site."""

    name: str
    word: Word
    source: SourceLocation


def linear_stages(contract: Contract) -> tuple[LinearStage, ...]:
    """Extract a simple, ordered call chain without rewriting its semantics.

    This profile recognizes one cell input and one cell result with a final
    acceptance flag. Intermediate cells are not automatically u32 values.
    A backend must establish any narrower representation it requires.
    """
    if (len(contract.inputs) != 1 or len(contract.outputs) != 1 or not contract.accept_flag
            or len(contract.authorizers) != 1):
        raise CompileError("linear stages require one input, one output, one role and an acceptance flag")
    calls = contract.word.body
    if len(calls) < 2:
        raise CompileError("linear stages require at least two top-level word calls")
    stages = []
    for index, call in enumerate(calls):
        word, at = call.instruction, call.source
        expected = ("cell", "cell") if index == len(calls) - 1 else ("cell",)
        if (not isinstance(word, Word) or word.location != "script" or word.host_uses
                or word.takes != ("cell",) or word.gives != expected or not word.name):
            raise at.error("linear stages require ordered cell words with a final value and flag")
        stages.append(LinearStage(f"{word.name}@{index}", word,
                                  SourceLocation(at.line, at.column, at.module or contract.word_source.module)))
    return tuple(stages)


def _effect(comment):
    terms = comment.text.split()
    if terms.count("--") != 1:
        raise comment.error("business word requires an ordinary stack-effect comment")
    split = terms.index("--")
    before, after = terms[:split], terms[split + 1:]
    if any(item in {"(", ")"} for item in terms):
        raise comment.error("invalid stack-effect comment")
    return ("cell",) * len(before), ("cell",) * len(after)


def _compile_business_words(source, definitions):
    """Check business words in source order without rewriting their tokens.

    A builder leaves a host record address. Keep its dictionary binding so
    later words cannot resolve to an older business definition or primitive.
    """
    frontend = SourceCompiler("")
    frontend.tokens = Tokens(source)
    for start, name, stack_effect in definitions:
        if stack_effect is None:
            declared = Token(name.text, name.line, name.column, name.module)
            frontend.words[name.name] = Word((), ("cell",), (), "host", host_uses=(declared,), name=name.name)
            continue
        frontend.tokens.offset = start.start
        at = next(frontend.tokens)
        try:
            frontend.define(at, stack_effect=stack_effect)
        except RecursionError as error:
            raise at.error("conditional nesting exceeds the compiler's recursion limit") from error
    return frontend


def _label(token, what):
    if token.kind != "string" or not token.text or "\x00" in token.text:
        raise token.error(f"expected a nonempty {what} S\" string")
    return token.text


def _read_contract(items, token, business):
    stack = []
    word_name = None
    inputs, outputs, roles = [], [], []
    accept = False
    allow_split = False
    names = set()
    pos = 0

    def take(count, at):
        if len(stack) < count:
            raise at.error(f"{at.text} has insufficient builder operands")
        values = stack[-count:]
        del stack[-count:]
        return values

    while pos < len(items):
        at = items[pos]
        pos += 1
        if at.kind == "comment":
            continue
        if at.kind == "string":
            stack.append(("string", _label(at, "name")))
            continue
        if at.name == "[']":
            if pos >= len(items) or items[pos].kind != "word":
                raise at.error("['] requires a previously defined business word")
            name = items[pos]
            pos += 1
            if name.name not in business:
                raise name.error(f"undefined business word {name.text!r}")
            stack.append(("xt", name.name))
        elif at.name == "4g-contract":
            (xt,) = take(1, at)
            if xt[0] != "xt" or word_name is not None:
                raise at.error("4G-CONTRACT expects one business execution token")
            word_name = xt[1]
            stack.append(("contract", None))
        elif at.name in ("4g-u32", "4g-public"):
            stack.append(("type", "u32") if at.name == "4g-u32" else ("visibility", "public"))
        elif at.name in ("4g-consume", "4g-produce"):
            contract, name, kind, place, visibility = take(5, at)
            if tuple(value[0] for value in (contract, name, kind, place, visibility)) != (
                "contract", "string", "type", "string", "visibility"
            ):
                raise at.error(f"{at.text} requires contract, name, type, place and visibility")
            if name[1] in names:
                raise at.error(f"duplicate port name {name[1]!r}")
            names.add(name[1])
            port = Port(name[1], kind[1], place[1], visibility[1])
            (inputs if at.name == "4g-consume" else outputs).append(port)
            stack.append(contract)
        elif at.name == "4g-accept-flag":
            (contract,) = take(1, at)
            if contract[0] != "contract" or accept:
                raise at.error("4G-ACCEPT-FLAG requires a contract and may appear once")
            accept = True
            stack.append(contract)
        elif at.name == "4g-authorize":
            contract, role = take(2, at)
            if contract[0] != "contract" or role[0] != "string":
                raise at.error("4G-AUTHORIZE requires a contract and role")
            if role[1] in roles:
                raise at.error(f"duplicate authorization role {role[1]!r}")
            roles.append(role[1])
            stack.append(contract)
        elif at.name == "4g-allow-split":
            (contract,) = take(1, at)
            if contract[0] != "contract" or allow_split:
                raise at.error("4G-ALLOW-SPLIT requires a contract and may appear once")
            allow_split = True
            stack.append(contract)
        else:
            raise at.error(f"unsupported contract builder word {at.text!r}")
    if stack != [("contract", None)] or word_name is None:
        raise token.error("contract builder must leave exactly one contract")
    if not inputs or not outputs or not accept:
        raise token.error("contract requires input, output and acceptance flag")
    if not roles:
        raise token.error("contract requires an explicit authorization role")
    return word_name, tuple(inputs), tuple(outputs), tuple(roles), allow_split


def parse_contract(source: str, *, entry: str, source_path: Path | str | None = None) -> Contract:
    """Freeze a contract's visible word binding without executing host Forth.

    Supported business operands are checked as signed 64-bit cells by the
    existing compiler.  Every port is a public u32 obligation that the backend
    must enforce at entry and on accepted outputs.  Unknown Forth construction
    words, arbitrary source imports, and transaction effects are rejected.
    """
    if not isinstance(source, str) or not isinstance(entry, str) or not entry.strip():
        raise ValueError("source and nonempty entry must be strings")
    normalized = source.replace("\r\n", "\n").replace("\r", "\n")
    module = str(source_path) if source_path is not None else None
    items = list(_tokens(normalized, module))
    definitions = []
    business = set()
    selected = None
    dependency_sha256 = None
    saw_builder = False
    pos = 0
    while pos < len(items):
        at = items[pos]
        pos += 1
        if at.kind == "comment" or (at.kind == "word" and at.name == "decimal"):
            continue
        if at.kind == "word" and at.name == "require":
            line_prefix = normalized[normalized.rfind("\n", 0, at.start) + 1:at.start]
            if (saw_builder or line_prefix.strip() or pos >= len(items)
                    or items[pos].kind != "word" or items[pos].line != at.line
                    or items[pos].text != "stdlib/contract.fth"):
                raise at.error("only line-leading REQUIRE stdlib/contract.fth is supported before builders")
            path_token = items[pos]
            pos += 1
            lookahead = pos
            while lookahead < len(items) and items[lookahead].line == at.line and items[lookahead].kind == "comment":
                lookahead += 1
            if lookahead < len(items) and items[lookahead].line == at.line:
                raise path_token.error("REQUIRE must be the only instruction on its line")
            try:
                library = files("fourthgraph.stdlib").joinpath("contract.fth").read_bytes()
            except OSError as error:
                raise at.error("the bundled contract library is unavailable") from error
            digest = sha256(library).hexdigest()
            if digest != CONTRACT_LIBRARY_SHA256:
                raise at.error("the bundled contract library is not the audited static adapter version")
            dependency_sha256 = digest
            continue
        if at.kind != "word" or at.text != ":":
            raise at.error("only DECIMAL and colon definitions are supported")
        if pos >= len(items) or items[pos].kind != "word" or items[pos].text in {":", ";"}:
            raise at.error("expected a Forth definition name")
        name = items[pos]
        pos += 1
        if name.name in {"[']", 's"', "decimal"} or name.name.startswith("4g-"):
            raise name.error("redefinition of a contract builder word is not supported")
        if pos >= len(items) or items[pos].kind != "comment":
            raise name.error("expected a stack-effect comment")
        stack_effect = _effect(items[pos])
        pos += 1
        body_start = pos
        while pos < len(items) and not (items[pos].kind == "word" and items[pos].text == ";"):
            if items[pos].kind == "word" and items[pos].text == ":":
                raise items[pos].error("nested definitions are not supported")
            pos += 1
        if pos == len(items):
            raise name.error("unterminated Forth definition")
        body = items[body_start:pos]
        pos += 1
        meaningful = [item for item in body if item.kind != "comment"]
        is_builder = bool(meaningful and meaningful[0].kind == "word" and meaningful[0].name == "[']")
        if is_builder:
            if name.name in CONTROL or name.name == "i":
                raise name.error("redefinition of a control word as a contract builder is not supported")
            saw_builder = True
            if name.name == entry.casefold():
                selected = (name, tuple(definitions), _read_contract(body, name, business))
            business.discard(name.name)
            definitions.append((at, name, None))
        else:
            if any(item.kind == "string" for item in body):
                raise name.error("business S-strings are not supported")
            definitions.append((at, name, stack_effect))
            business.add(name.name)
            if name.name == entry.casefold():
                selected = None
    if selected is None:
        raise CompileError(f"undefined contract builder {entry!r}")
    contract_name, visible_defs, parsed = selected
    name, inputs, outputs, roles, allow_split = parsed
    frontend = _compile_business_words(normalized, visible_defs)
    word = frontend.words.get(name)
    if word is None or name not in frontend.definitions:
        raise contract_name.error(f"undefined business word {name!r}")
    if word.location != "script":
        raise contract_name.error("business word must be deployable Script")
    if len(word.takes) != len(inputs) or len(word.gives) != len(outputs) + 1:
        raise contract_name.error("contract ports do not match the business word stack effect")
    at = frontend.definitions[name]
    return Contract(contract_name.text, word, SourceLocation(at.line, at.column, at.module or module),
                    inputs, outputs, roles, True, sha256(source.encode("utf-8")).hexdigest(), allow_split,
                    dependency_sha256)
