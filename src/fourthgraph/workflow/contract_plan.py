"""Read an exploratory contract and build a logical, non-transactional CPN."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.compiler.contract_frontend import parse_contract
from fourthgraph.compiler.source import PROJECT_VERSION, CompileError, evaluate
from fourthgraph.workflow.semantic_cpn import Arc, Marking, Net, NotEnabled, Place, Rejected, SemanticError, Token, Transition


def build_net(contract):
    """Map declared resources and one bound Forth word to a semantic net."""
    places = {}
    for port in (*contract.inputs, *contract.outputs):
        place = Place(port.place, "resource", port.type, port.visibility)
        if port.place in places and places[port.place] != place:
            raise SemanticError(f"inconsistent resource contract for {port.place!r}")
        places[port.place] = place
    at = contract.word_source
    source = f"{at.line}:{at.column}"
    relation = sha256(b"4thgraph/contract-relation/v1\0" + PROJECT_VERSION.encode("utf-8") + b"\0"
                      + bytes.fromhex(contract.source_sha256)
                      + b"\0" + source.encode("ascii") + b"\0" + contract.word.name.encode("utf-8")).hexdigest()
    transition = Transition(
        contract.name, contract.word.name,
        tuple(Arc(port.name, port.place, "consume") for port in contract.inputs),
        tuple(Arc(port.name, port.place, "produce") for port in contract.outputs),
        relation, roles=contract.authorizers, accept_flag=contract.accept_flag, source=source,
    )
    return Net(tuple(places.values()), (transition,))


def plan(source, entry, *, source_path=None):
    contract = parse_contract(source, entry=entry, source_path=source_path)
    net = build_net(contract)
    return contract, net, {
        "schema_version": 1,
        "kind": "semantic-cpn",
        "compiler_version": PROJECT_VERSION,
        "source_sha256": contract.source_sha256,
        "graph_sha256": net.digest,
        "graph": net.describe(),
        "scope": "Logical model only. No transaction, signature, proof or Script has been validated.",
        "identity_scope": "Graph identity includes source bytes and compiler version; imports and a complete compiler dependency fingerprint are not supported.",
    }


def simulate(contract, net, values, roles):
    """Run a pure, non-cryptographic relation against explicitly provided tokens."""
    if len(values) != len(contract.inputs):
        raise SemanticError("one value is required for each contract input")
    tokens = tuple(Token(f"input-{i}", port.place, value)
                   for i, (port, value) in enumerate(zip(contract.inputs, values, strict=True)))
    marking = Marking(tokens)
    bindings = {port.name: token.id for port, token in zip(contract.inputs, tokens, strict=True)}
    try:
        result = net.fire(marking, contract.name, bindings,
                          tuple(f"output-{i}" for i in range(len(contract.outputs))),
                          lambda _transition, data: evaluate(contract.word, *data), roles=roles)
    except NotEnabled as error:
        return {"status": "waiting", "reason": str(error)}
    except Rejected as error:
        return {"status": "rejected", "reason": str(error)}
    return {"status": "accepted", "outputs": [
        {"port": port.name, "place": port.place, "value": token.value}
        for port, token in zip(contract.outputs, result.tokens, strict=True)
    ]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--entry", required=True)
    parser.add_argument("--value", type=int, action="append", help="simulate one ordered input, repeatable")
    parser.add_argument("--role", action="append", default=[], help="simulate an available role, not a signature")
    parser.add_argument("--counter-state", type=int, help="build the restricted counter lock for this state")
    parser.add_argument("--holder-key", help="compressed holder public key as hex")
    parser.add_argument("--fee-sats", type=int, default=1000, help="fixed successor fee for the counter lock")
    args = parser.parse_args(argv)
    try:
        if (args.counter_state is None) != (args.holder_key is None):
            raise ValueError("--counter-state and --holder-key must be supplied together")
        source = args.source.read_bytes().decode("utf-8")
        contract, net, report = plan(source, args.entry, source_path=args.source)
        if args.value is not None:
            report["simulation"] = simulate(contract, net, args.value, args.role)
        if args.counter_state is not None:
            from fourthgraph.workflow.contract_counter import compile_counter

            lock = compile_counter(contract, state=args.counter_state,
                                   owner_key=bytes.fromhex(args.holder_key), fee_sats=args.fee_sats)
            report["counter_lock"] = {
                "profile": "documented-counter-bip143-all",
                "state": lock.state,
                "holder_key": lock.owner_key.hex(),
                "fee_sats": lock.fee_sats,
                "script_hex": lock.script.hex(),
                "code_sha256": lock.code_sha256,
                "status": "built",
            }
        print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    except (OSError, ValueError, CompileError, SemanticError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
