"""Build a narrow logical CPN directly using the existing Forth evaluator.

The vocabulary constructs the existing typed graph objects in memory; no
serialized graph or new Forth interpreter is involved. Only a deliberately
small build-time profile is supported. Forth source is trusted local code.
"""
from hashlib import sha256
from pathlib import Path, PurePosixPath
import re

from fourthgraph.compiler.source import (
    BUILTIN_WORDS, CompileError, Conditional, SourceCompiler, Word, bounded_expansion, evaluate,
    MAX_EXPANSION,
)
from fourthgraph.compiler.wordsets import Primitive
from fourthgraph.workflow.logical_cpn import Arc, LogicalCPN, Place, Transition
from fourthgraph.workflow.path_verify import _read

IDENTIFIER = re.compile(r'[a-z][a-z0-9_-]*\Z')
PARTY = re.compile(r'[a-zA-Z][a-zA-Z0-9_-]*\Z')
SOURCE_PATH = re.compile(r'[a-zA-Z0-9_.\-/]+\Z')
MAX_PLACES = 64
MAX_TRANSITIONS = 64
MAX_ARCS = 256


def _text(raw, label, *, path=False, party=False):
    if not isinstance(raw, bytes):
        raise CompileError(f'{label} requires a byte-string literal')
    try:
        text = raw.decode('ascii')
    except UnicodeDecodeError as error:
        raise CompileError(f'{label} must be ASCII') from error
    if path:
        parts = PurePosixPath(text)
        if not SOURCE_PATH.fullmatch(text) or parts.is_absolute() or any(x in ('..', '.') for x in parts.parts):
            raise CompileError(f'{label} must be a safe relative source path')
    elif not (PARTY if party else IDENTIFIER).fullmatch(text):
        raise CompileError(f'{label} must be a valid ASCII identifier')
    return text


class _GraphBuilder:
    def __init__(self):
        self.places = []
        self.transitions = []
        self.pending = None
        self.shares = []
        self.arc_count = 0

    def place(self, name, lower, upper):
        name = _text(name, 'place')
        if self.pending is not None or self.transitions:
            raise CompileError('all places must be declared before transitions')
        if len(self.places) >= MAX_PLACES or any(item.name == name for item in self.places):
            raise CompileError('duplicate place or place limit exceeded')
        if type(lower) is not int or type(upper) is not int or lower > upper:
            raise CompileError('place bounds must be an inclusive integer interval')
        self.places.append(Place(name, 'cell', metadata={'kind': 'variable', 'min': lower, 'max': upper}))

    def _finish_transition(self):
        if self.pending is None:
            return
        name, word, party, source, inputs = self.pending
        if not inputs:
            raise CompileError(f'{name}: a formula transition must have inputs')
        self.transitions.append(Transition(name, tuple(inputs), (), word,
            {'party': party, 'source': source, 'arguments': [arc.name for arc in inputs], 'accept': 'zero'}))
        self.pending = None

    def transition(self, name, word, party, source):
        name, word = _text(name, 'transition'), _text(word, 'formula word')
        party, source = _text(party, 'party', party=True), _text(source, 'formula source', path=True)
        if self.shares:
            raise CompileError('all transitions must precede sharing declarations')
        self._finish_transition()
        if len(self.transitions) >= MAX_TRANSITIONS or any(item.name == name for item in self.transitions):
            raise CompileError('duplicate transition or transition limit exceeded')
        self.pending = (name, word, party, source, [])

    def arc(self, port, place):
        port, place = _text(port, 'port'), _text(place, 'input place')
        if self.pending is None:
            raise CompileError('input arc requires a transition')
        inputs = self.pending[4]
        if not any(item.name == place for item in self.places):
            raise CompileError(f'unknown input place {place!r}')
        if any(item.name == port or item.place == place for item in inputs):
            raise CompileError('duplicate input port or place on transition')
        self.arc_count += 1
        if self.arc_count > MAX_ARCS:
            raise CompileError('arc limit exceeded')
        inputs.append(Arc(port, place, 'cell'))

    def sharing(self, port, place):
        port, place = _text(port, 'shared port'), _text(place, 'shared place')
        self._finish_transition()
        endpoints = tuple((transition.name, arc.name) for transition in self.transitions
                          for arc in transition.inputs if arc.name == port and arc.place == place)
        if len(endpoints) < 2 or endpoints in self.shares:
            raise CompileError('sharing requires a new group of at least two connected ports')
        self.shares.append(endpoints)

    def finish(self):
        self._finish_transition()
        if not self.places or not self.transitions:
            raise CompileError('CPN requires at least one place and transition')
        return LogicalCPN(tuple(self.places), tuple(self.transitions)), tuple(self.shares)


def _primitive(takes, handler):
    def run(*values):
        handler(*values)
        return ()
    return Primitive(tuple(takes.split()), (), None, run, 'typed CPN build', build_only=True)


def _check_body(body, allowed):
    pending, seen = [body], set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        for located in current:
            item = located.instruction
            if isinstance(item, Word):
                pending.append(item.body)
            elif isinstance(item, Conditional):
                pending.extend((item.yes, item.no))
            elif isinstance(item, Primitive):
                if item.location == 'host' or (item.build_only and id(item) not in allowed):
                    raise located.source.error('unapproved host or build-time word in CPN source')


def load_forth_graph(path):
    """Return typed graph, typed sharing groups, and Forth-source identity.

    The source is compiled by the existing Forth compiler and its graph word
    is executed once by the existing evaluator. Imports and unapproved host
    operations are not part of this bounded profile.
    """
    path = Path(path).resolve(strict=True)
    raw = _read(path, 1024 * 1024)
    builder = _GraphBuilder()
    words = {'cpn-place': _primitive('bytes cell cell', builder.place),
             'transition': _primitive('bytes bytes bytes bytes', builder.transition),
             'arc': _primitive('bytes bytes', builder.arc),
             'sharing': _primitive('bytes bytes', builder.sharing)}
    allowed = {id(value) for value in words.values()}

    class GraphCompiler(SourceCompiler):
        def declaration(self, token):
            if token.name == 'require':
                raise token.error('REQUIRE is not supported in this Forth CPN profile')
            if token.name != ':':
                raise token.error('only colon definitions are supported in this Forth CPN profile')
            return super().declaration(token)

        def require_file(self, at):
            raise at.error('REQUIRE is not supported in this Forth CPN profile')

        def define(self, at):
            name = self.tokens.peek()
            if name is not None and (name.name in self.words or name.name in BUILTIN_WORDS):
                raise name.error('CPN build, builtin, and source words cannot be redefined')
            return super().define(at)

    compiler = GraphCompiler(raw.decode('utf-8'), vocabulary=words, source_path=path)
    entry = compiler.words.get('cpn-graph')
    if not isinstance(entry, Word) or entry.takes or entry.gives:
        raise CompileError('expected : cpn-graph ( -- ) ... ;')
    if bounded_expansion(entry.body, limit=MAX_EXPANSION) > MAX_EXPANSION:
        raise CompileError('CPN Forth entry exceeds the existing expansion limit')
    _check_body(entry.body, allowed)

    def call(instruction, at, args):
        if id(instruction) not in allowed:
            raise at.error('unapproved CPN build primitive')
        return instruction.run(*args)

    if evaluate(entry, build_call=call):
        raise CompileError('CPN graph entry must leave an empty stack')
    graph, shares = builder.finish()
    return graph, shares, 'forth-cpn-source-sha256/1:' + sha256(raw).hexdigest()
