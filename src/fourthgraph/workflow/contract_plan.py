"""Read an exploratory contract and build a logical, non-transactional CPN."""

import argparse
from collections import defaultdict, deque
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.compiler.contract_frontend import linear_stages, parse_contract
from fourthgraph.compiler.source import PROJECT_VERSION, CompileError, evaluate
from fourthgraph.workflow.semantic_cpn import Arc, Marking, Net, NotEnabled, Place, Rejected, SemanticError, Token, Transition


def build_net(contract):
    """Map declared resources and supported bound Forth calls to a semantic net."""
    places = {}
    for port in (*contract.inputs, *contract.outputs):
        place = Place(port.place, "resource", port.type, port.visibility)
        if port.place in places and places[port.place] != place:
            raise SemanticError(f"inconsistent resource contract for {port.place!r}")
        places[port.place] = place
    def relation(word, at):
        source = f"{at.line}:{at.column}"
        digest = sha256(b"4thgraph/contract-relation/v1\0" + PROJECT_VERSION.encode("utf-8") + b"\0"
                        + bytes.fromhex(contract.source_sha256) + b"\0"
                        + (bytes.fromhex(contract.dependency_sha256) if contract.dependency_sha256 else b"no-dependency")
                        + b"\0" + source.encode("ascii")
                        + b"\0" + word.name.encode("utf-8")).hexdigest()
        return digest, source

    try:
        stages = linear_stages(contract)
    except CompileError:
        stages = ()
    if not stages:
        digest, source = relation(contract.word, contract.word_source)
        transition = Transition(
            contract.name, contract.word.name,
            tuple(Arc(port.name, port.place, "consume") for port in contract.inputs),
            tuple(Arc(port.name, port.place, "produce") for port in contract.outputs),
            digest, roles=contract.authorizers, accept_flag=contract.accept_flag, source=source,
        )
        return Net(tuple(places.values()), (transition,))

    transitions = []
    for index, stage in enumerate(stages):
        last = index == len(stages) - 1
        input_place = contract.inputs[0].place if index == 0 else f"__4g_value_{index - 1}"
        output_place = contract.outputs[0].place if last else f"__4g_value_{index}"
        if not last:
            if output_place in places:
                raise SemanticError(f"reserved intermediate place {output_place!r} is already declared")
            places[output_place] = Place(output_place, "value", "cell", contract.inputs[0].visibility)
        digest, source = relation(stage.word, stage.source)
        transitions.append(Transition(
            stage.name, stage.word.name,
            (Arc(contract.inputs[0].name if index == 0 else "value", input_place, "consume"),),
            (Arc(contract.outputs[0].name if last else "value", output_place, "produce"),),
            digest, roles=contract.authorizers, accept_flag=last, source=source,
        ))
    return Net(tuple(places.values()), tuple(transitions))


def plan(source, entry, *, source_path=None):
    contract = parse_contract(source, entry=entry, source_path=source_path)
    net = build_net(contract)
    return contract, net, {
        "schema_version": 1,
        "kind": "semantic-cpn",
        "compiler_version": PROJECT_VERSION,
        "source_sha256": contract.source_sha256,
        "dependency_sha256": contract.dependency_sha256,
        "graph_sha256": net.digest,
        "graph": net.describe(),
        "contract": {"allow_split": contract.allow_split, "authorizers": contract.authorizers},
        "atomicity": {
            "logical_transitions": [transition.name for transition in net.transitions],
            "intermediate_commit_allowed": contract.allow_split,
            "scope": "Individual graph steps are simulation, not authorized transaction boundaries. "
                     "Unless split is explicitly permitted the complete entry must commit atomically.",
        },
        "scope": "Logical model only. No transaction, signature, proof or Script has been validated.",
        "identity_scope": "Graph identity includes source bytes, the pinned contract library digest when imported, and compiler version; it is not a complete compiler dependency fingerprint.",
    }


def node_view(report, name):
    """Project one logical transition and its incident arcs without raw artifacts."""
    graph = report["graph"]
    match = next((transition for transition in graph["transitions"] if transition["name"] == name), None)
    if match is None:
        raise SemanticError(f"unknown CPN transition {name!r}")
    places = {place["name"]: place for place in graph["places"]}
    ports = {arc["place"] for direction in ("inputs", "outputs") for arc in match[direction]}
    neighbors = defaultdict(list)
    for other in graph["transitions"]:
        if other is match:
            continue
        for direction in ("inputs", "outputs"):
            for arc in other[direction]:
                if arc["place"] in ports:
                    neighbors[arc["place"]].append({"transition": other["name"], "port": arc["port"],
                                                    "mode": arc["mode"]})
    node = dict(match)
    for direction in ("inputs", "outputs"):
        node[direction] = [
            {**arc, "value_type": places[arc["place"]]["value_type"],
             "place_kind": places[arc["place"]]["kind"],
             "visibility": places[arc["place"]]["visibility"],
             "adjacent_arcs": neighbors.get(arc["place"], []), "binding": "logical-only"}
            for arc in match[direction]
        ]
    view = {
        "schema_version": 1, "kind": "semantic-cpn-node",
        **{key: report[key] for key in ("compiler_version", "source_sha256", "dependency_sha256", "graph_sha256")},
        "node": node, "scope": report["scope"], "execution_binding": "unbound",
    }
    if "simulation" in report:
        view["graph_simulation_status"] = report["simulation"]["status"]
    return view


def _bind_inputs(original_arcs, edited_arcs, tokens):
    """Reserve named tokens first, then pair the remaining inputs by place and order."""
    edited_ports = {arc.port for arc in edited_arcs}
    bindings = {}
    remaining = defaultdict(deque)
    for arc, token in zip(original_arcs, tokens, strict=True):
        if arc.port in edited_ports:
            bindings[arc.port] = token.id
        else:
            remaining[token.place].append(token.id)

    for arc in edited_arcs:
        if arc.port in bindings:
            continue
        candidates = remaining[arc.place]
        if not candidates:
            raise SemanticError(f"renamed port {arc.port!r} has no unmatched input token at {arc.place!r}")
        bindings[arc.port] = candidates.popleft()
    return bindings


def simulate(contract, net, values, roles):
    """Simulate a user-supplied graph with calculations from the bound contract.

    The graph controls routing and role availability; its relation identifiers
    do not load or execute code. Each ordered transition must still match the
    name, arity and flag convention of its bound calculation.
    """
    source_net = build_net(contract)

    def result_record(status, **data):
        return {"status": status, "graph_matches_contract": net == source_net,
                "calculation_source": "contract-bound Forth words; graph relation identifiers are not executed",
                **data}

    if len(values) != len(contract.inputs):
        raise SemanticError("one value is required for each contract input")
    if len(net.transitions) != len(source_net.transitions):
        raise SemanticError("simulation requires the contract's transition count")
    for actual, expected in zip(net.transitions, source_net.transitions, strict=True):
        if (actual.name != expected.name or len(actual.inputs) != len(expected.inputs)
                or len(actual.outputs) != len(expected.outputs) or actual.accept_flag != expected.accept_flag):
            raise SemanticError(f"simulation requires transition {expected.name!r} in contract order "
                                "with its original port counts and acceptance flag")

    words = ((contract.word,) if len(source_net.transitions) == 1
             else tuple(stage.word for stage in linear_stages(contract)))
    tokens = tuple(Token(f"input-{i}", port.place, value)
                   for i, (port, value) in enumerate(zip(contract.inputs, values, strict=True)))
    marking = Marking(tokens)
    roles = frozenset(roles)
    try:
        for index, (transition, expected, word) in enumerate(zip(net.transitions, source_net.transitions,
                                                                words, strict=True)):
            bindings = _bind_inputs(expected.inputs, transition.inputs, tokens)
            output_ids = tuple(f"output-{index}-{i}" for i in range(len(transition.outputs)))
            marking = net.fire(marking, transition.name, bindings, output_ids,
                               lambda _transition, data, word=word: evaluate(word, *data), roles=roles)
            by_id = {token.id: token for token in marking.tokens}
            tokens = tuple(by_id[token_id] for token_id in output_ids)
    except NotEnabled as error:
        return result_record("waiting", reason=str(error))
    except Rejected as error:
        return result_record("rejected", reason=str(error))

    return result_record("accepted", outputs=[
        {"port": arc.port, "place": token.place, "value": token.value}
        for arc, token in zip(net.transitions[-1].outputs, tokens, strict=True)
    ])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--entry", required=True)
    parser.add_argument("--value", type=int, action="append", help="simulate one ordered input, repeatable")
    parser.add_argument("--role", action="append", default=[], help="simulate an available role, not a signature")
    parser.add_argument("--node", metavar="NAME", help="show one logical CPN transition and its adjacent arcs")
    args = parser.parse_args(argv)
    try:
        source = args.source.read_bytes().decode("utf-8")
        contract, net, report = plan(source, args.entry, source_path=args.source)
        if args.value is not None:
            report["simulation"] = simulate(contract, net, args.value, args.role)
        if args.node is not None:
            print(json.dumps(node_view(report, args.node), ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        else:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    except (OSError, ValueError, CompileError, SemanticError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
