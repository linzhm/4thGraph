"""Typed semantic nets and an explicit, non-cryptographic reference marking.

A net describes logical resources and values. It does not validate Bitcoin
transactions, authenticate signers, enforce privacy, or supply an implementation
of a Forth word. The caller supplies the relation evaluator and available role
names. Private values in a reference marking remain visible to the caller.
"""

from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from typing import Callable


class SemanticError(ValueError):
    """Malformed semantic net, invalid marking, or invalid firing."""


class NotEnabled(SemanticError):
    """A semantic transition is waiting for a token or a role."""


class Rejected(SemanticError):
    """The invoked relation returned a false acceptance flag."""


def _name(value, label):
    if not isinstance(value, str) or not value or value != value.strip():
        raise SemanticError(f"{label} must be a nonempty name")
    return value


def _value(value, value_type):
    if value_type == "u32":
        if type(value) is not int or not 0 <= value < 2**32:
            raise SemanticError("u32 value outside [0, 2^32)")
    elif value_type == "cell":
        if type(value) is not int or not -(2**63) <= value < 2**63:
            raise SemanticError("cell value outside the 64-bit signed domain")
    elif value_type == "route":
        if type(value) is not int or value not in (0, 1):
            raise SemanticError("route must be 0 or 1")
    elif value_type == "bytes":
        if not isinstance(value, bytes):
            raise SemanticError("bytes value must be bytes")
    else:
        raise SemanticError(f"unsupported value type {value_type!r}")


@dataclass(frozen=True)
class Place:
    name: str
    kind: str
    value_type: str
    visibility: str = "public"


@dataclass(frozen=True)
class Arc:
    port: str
    place: str
    mode: str


@dataclass(frozen=True)
class Transition:
    name: str
    word: str
    inputs: tuple[Arc, ...]
    outputs: tuple[Arc, ...]
    relation_sha256: str
    roles: tuple[str, ...] = ()
    accept_flag: bool = True
    source: str = ""

    def __post_init__(self):
        object.__setattr__(self, "inputs", tuple(self.inputs))
        object.__setattr__(self, "outputs", tuple(self.outputs))
        object.__setattr__(self, "roles", tuple(self.roles))


@dataclass(frozen=True)
class Token:
    id: str
    place: str
    value: object


@dataclass(frozen=True)
class Marking:
    tokens: tuple[Token, ...]
    seen: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self):
        tokens = tuple(self.tokens)
        ids = [_name(token.id, "token id") for token in tokens]
        if len(ids) != len(set(ids)):
            raise SemanticError("duplicate token id in marking")
        seen = frozenset(self.seen) | frozenset(ids)
        for token_id in seen:
            _name(token_id, "seen token id")
        object.__setattr__(self, "tokens", tokens)
        object.__setattr__(self, "seen", seen)


@dataclass(frozen=True)
class Net:
    places: tuple[Place, ...]
    transitions: tuple[Transition, ...]

    def __post_init__(self):
        object.__setattr__(self, "places", tuple(self.places))
        object.__setattr__(self, "transitions", tuple(self.transitions))
        self.validate()

    def validate(self):
        places = {}
        for place in self.places:
            _name(place.name, "place")
            if place.name in places:
                raise SemanticError(f"duplicate place {place.name!r}")
            if place.kind not in ("resource", "value", "evidence"):
                raise SemanticError(f"unknown place kind {place.kind!r}")
            if place.value_type not in ("u32", "cell", "route", "bytes"):
                raise SemanticError(f"unsupported value type {place.value_type!r}")
            if place.visibility not in ("public", "private"):
                raise SemanticError(f"unknown visibility {place.visibility!r}")
            places[place.name] = place
        names = set()
        for transition in self.transitions:
            _name(transition.name, "transition")
            _name(transition.word, "word")
            if transition.name in names:
                raise SemanticError(f"duplicate transition {transition.name!r}")
            names.add(transition.name)
            if type(transition.accept_flag) is not bool:
                raise SemanticError("accept_flag must be boolean")
            if not isinstance(transition.source, str):
                raise SemanticError("source must be a string")
            if (not isinstance(transition.relation_sha256, str)
                    or len(transition.relation_sha256) != 64
                    or any(ch not in "0123456789abcdef" for ch in transition.relation_sha256)):
                raise SemanticError("relation_sha256 must be a lowercase SHA-256 digest")
            if len(set(transition.roles)) != len(transition.roles):
                raise SemanticError("duplicate role")
            for role in transition.roles:
                _name(role, "role")
            for arcs, legal in ((transition.inputs, {"consume", "read"}),
                                (transition.outputs, {"produce"})):
                ports = set()
                for arc in arcs:
                    _name(arc.port, "port")
                    if arc.port in ports:
                        raise SemanticError(f"duplicate port {arc.port!r}")
                    ports.add(arc.port)
                    if arc.place not in places or arc.mode not in legal:
                        raise SemanticError(f"invalid arc {arc.port!r}")
                    if arc.mode == "read" and places[arc.place].kind == "resource":
                        raise SemanticError("resource inputs must be consumed")
        return self

    def describe(self):
        return {"schema_version": 1,
                "places": [asdict(place) for place in self.places],
                "transitions": [asdict(transition) for transition in self.transitions]}

    def encode(self):
        return json.dumps(self.describe(), ensure_ascii=True, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("ascii")

    @classmethod
    def decode(cls, encoded):
        """Decode canonical graph bytes and reject unknown or noncanonical data."""
        try:
            doc = json.loads(encoded)
            if set(doc) != {"schema_version", "places", "transitions"} or type(doc["schema_version"]) is not int or doc["schema_version"] != 1:
                raise SemanticError("unsupported semantic graph schema")
            places = tuple(Place(**item) for item in doc["places"])
            transitions = tuple(Transition(
                name=item["name"], word=item["word"],
                inputs=tuple(Arc(**arc) for arc in item["inputs"]),
                outputs=tuple(Arc(**arc) for arc in item["outputs"]),
                roles=tuple(item["roles"]), accept_flag=item["accept_flag"],
                source=item["source"], relation_sha256=item["relation_sha256"],
            ) for item in doc["transitions"])
            net = cls(places, transitions)
            if net.encode() != encoded:
                raise SemanticError("semantic graph is not canonically encoded")
            return net
        except (TypeError, KeyError, json.JSONDecodeError, UnicodeDecodeError) as error:
            raise SemanticError("invalid semantic graph encoding") from error

    @property
    def digest(self):
        return sha256(b"4thgraph/semantic-cpn/v1\0" + self.encode()).hexdigest()

    def transition(self, name):
        for transition in self.transitions:
            if transition.name == name:
                return transition
        raise SemanticError(f"unknown transition {name!r}")

    def _binding(self, marking, name, bindings, roles):
        if not isinstance(marking, Marking) or not isinstance(bindings, dict):
            raise SemanticError("expected a Marking and port binding dictionary")
        transition = self.transition(name)
        places = {place.name: place for place in self.places}
        tokens = {token.id: token for token in marking.tokens}
        for token in marking.tokens:
            if token.place not in places:
                raise SemanticError(f"unknown token place {token.place!r}")
            _value(token.value, places[token.place].value_type)
        if set(bindings) != {arc.port for arc in transition.inputs}:
            raise SemanticError("bindings must name every input port exactly once")
        if not set(transition.roles) <= set(roles):
            raise NotEnabled("required role is unavailable")
        selected, consumed = [], set()
        for arc in transition.inputs:
            token = tokens.get(bindings[arc.port])
            if token is None:
                raise NotEnabled(f"token for port {arc.port!r} is unavailable")
            if token.place != arc.place:
                raise SemanticError(f"token for port {arc.port!r} belongs to another place")
            if arc.mode == "consume":
                if token.id in consumed:
                    raise SemanticError("a token cannot be consumed twice")
                consumed.add(token.id)
            selected.append(token)
        return transition, places, tuple(selected), consumed

    def enabled(self, marking, name, bindings, roles=()):
        """Check structural readiness only, not signatures or Script validity."""
        try:
            self._binding(marking, name, bindings, roles)
        except NotEnabled:
            return False
        return True

    def fire(self, marking, name, bindings, output_ids, evaluate: Callable, roles=()):
        """Evaluate a relation and return a fresh marking on acceptance.

        The callback receives the transition and ordered input values. It returns
        a tuple of output values followed by a Forth flag when accept_flag is set.
        output_ids gives one fresh identity per output port. Readiness and role
        names are simulation inputs, not authenticated transaction evidence.
        """
        transition, places, selected, consumed = self._binding(marking, name, bindings, roles)
        output_ids = tuple(output_ids)
        if len(output_ids) != len(transition.outputs):
            raise SemanticError("output identity count does not match ports")
        for token_id in output_ids:
            _name(token_id, "output token id")
        if len(set(output_ids)) != len(output_ids) or set(output_ids) & marking.seen:
            raise SemanticError("output token identities must be fresh")
        result = evaluate(transition, tuple(token.value for token in selected))
        if not isinstance(result, tuple):
            raise SemanticError("relation evaluator must return a tuple")
        expected = len(transition.outputs) + int(transition.accept_flag)
        if len(result) != expected:
            raise SemanticError("relation result does not match output ports")
        if transition.accept_flag:
            flag = result[-1]
            if type(flag) is not int or not -(2**63) <= flag < 2**63:
                raise SemanticError("acceptance flag must be a Forth cell")
            if flag == 0:
                raise Rejected(f"transition {name!r} rejected")
            result = result[:-1]
        created = []
        for token_id, arc, value in zip(output_ids, transition.outputs, result, strict=True):
            _value(value, places[arc.place].value_type)
            created.append(Token(token_id, arc.place, value))
        return Marking(tuple(token for token in marking.tokens if token.id not in consumed) + tuple(created),
                       marking.seen | frozenset(output_ids))
