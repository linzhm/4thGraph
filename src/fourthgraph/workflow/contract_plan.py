"""Read an exploratory contract and build a logical, non-transactional CPN."""

import argparse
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


def simulate(contract, net, values, roles):
    """Simulate a user-supplied graph with calculations from the bound contract.

    The graph controls routing and role availability; its relation identifiers
    do not load or execute code. Report deviations rather than prohibiting edits.
    """
    matches_source = net == build_net(contract)
    def result_record(status, **data):
        return {"status": status, "graph_matches_contract": matches_source,
                "calculation_source": "contract-bound Forth words; graph relation identifiers are not executed",
                **data}
    if len(values) != len(contract.inputs):
        raise SemanticError("one value is required for each contract input")
    tokens = tuple(Token(f"input-{i}", port.place, value)
                   for i, (port, value) in enumerate(zip(contract.inputs, values, strict=True)))
    marking = Marking(tokens)
    bindings = {port.name: token.id for port, token in zip(contract.inputs, tokens, strict=True)}
    try:
        if len(net.transitions) == 1:
            result = net.fire(marking, contract.name, bindings,
                              tuple(f"output-{i}" for i in range(len(contract.outputs))),
                              lambda _transition, data: evaluate(contract.word, *data), roles=roles)
        else:
            stages = linear_stages(contract)
            result = marking
            current = tokens[0].id
            for index, stage in enumerate(stages):
                transition = net.transitions[index]
                output_id = f"stage-{index}"
                result = net.fire(result, transition.name, {transition.inputs[0].port: current},
                                  (output_id,), lambda _transition, data: evaluate(stage.word, *data), roles=roles)
                current = output_id
    except NotEnabled as error:
        return result_record("waiting", reason=str(error))
    except Rejected as error:
        return result_record("rejected", reason=str(error))
    return result_record("accepted", outputs=[
        {"port": port.name, "place": port.place, "value": token.value}
        for port, token in zip(contract.outputs, result.tokens, strict=True)
    ])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--entry", required=True)
    parser.add_argument("--value", type=int, action="append", help="simulate one ordered input, repeatable")
    parser.add_argument("--role", action="append", default=[], help="simulate an available role, not a signature")
    args = parser.parse_args(argv)
    try:
        source = args.source.read_bytes().decode("utf-8")
        contract, net, report = plan(source, args.entry, source_path=args.source)
        if args.value is not None:
            report["simulation"] = simulate(contract, net, args.value, args.role)
        print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    except (OSError, ValueError, CompileError, SemanticError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
