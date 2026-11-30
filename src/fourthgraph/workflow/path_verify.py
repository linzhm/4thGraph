"""Check one supplied CPN path and optionally replay pinned transaction scripts.

This entry point performs no search, Forth execution, MPC, or proof generation.
The author-supplied spec is the trust policy; archive inclusion and current
unspent status are outside this check.
"""
import argparse
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
import lzma
from pathlib import Path
import re
import sys

from fourthgraph.compiler.forth_lex import _tokens
from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.logical_cpn import CPNError, parse_net
from fourthgraph.workflow.semantic_cpn import Arc, Marking, Net, Place, SemanticError, Token, Transition


class PathError(ValueError):
    pass


class EngineError(RuntimeError):
    """Script verification could not be completed by the pinned engine."""


def _object(value, required, optional=()):
    if not isinstance(value, dict) or set(required) - value.keys() or value.keys() - set(required) - set(optional):
        raise PathError(f"expected object with required {sorted(required)} and optional {sorted(optional)}")
    return value


def _name(value):
    if not isinstance(value, str) or not value or value != value.strip():
        raise PathError("expected a nonempty name")
    return value


def _array(value):
    if not isinstance(value, list):
        raise PathError("expected an array")
    return value


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PathError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _json(raw):
    try:
        return json.loads(raw, object_pairs_hook=_unique_pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(PathError("invalid JSON number")))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise PathError("invalid JSON") from error
    except RecursionError as error:
        raise PathError("JSON nesting exceeds the parser limit") from error


def _read(path, limit):
    with Path(path).open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise PathError(f"file exceeds {limit} bytes")
    return data


def _hash(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise PathError("expected lowercase SHA-256 hex")
    return value


def _outpoint(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}:(0|[1-9][0-9]*)", value):
        raise PathError("expected display-order lowercase txid:vout")
    if int(value.split(":", 1)[1]) >= 2**32:
        raise PathError("outpoint vout exceeds u32")
    return value


def _unique_names(items, label):
    names = [_name(item) for item in _array(items)]
    if len(names) != len(set(names)):
        raise PathError(f"duplicate {label}")
    return names


def _words(source, path):
    # This checks only explicit definition names. It neither resolves imports
    # nor compiles or executes the referenced words.
    tokens = list(_tokens(source, str(path)))
    words = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.kind == "word" and token.text == ":":
            if index + 1 >= len(tokens):
                raise PathError("missing Forth definition name")
            nxt = tokens[index + 1]
            if nxt.kind != "word" or nxt.text in (":", ";"):
                raise PathError("invalid Forth definition name")
            words.append(nxt.name)
            index += 2
            while index < len(tokens) and not (tokens[index].kind == "word" and tokens[index].text == ";"):
                if tokens[index].kind == "word" and tokens[index].text == ":":
                    raise PathError("nested Forth definition is unsupported")
                index += 1
            if index == len(tokens):
                raise PathError("unterminated Forth definition")
        index += 1
    return words


def _domains(rows, base):
    result = {}
    for row in _array(rows):
        _object(row, ("id", "purpose", "source", "source_sha256", "word"))
        name = _name(row["id"])
        if name in result or row["purpose"] not in ("construct", "validate", "authorize"):
            raise PathError("duplicate domain or invalid purpose")
        source = Path(_name(row["source"]))
        if source.is_absolute():
            raise PathError("Forth source must be relative to the spec directory")
        root = base.resolve()
        path = (root / source).resolve(strict=True)
        if not path.is_relative_to(root):
            raise PathError("Forth source leaves the spec directory")
        raw = _read(path, 1024 * 1024)
        if sha256(raw).hexdigest() != _hash(row["source_sha256"]):
            raise PathError(f"Forth source digest mismatch for {name}")
        words = _words(raw.decode("utf-8"), path)
        word = _name(row["word"]).casefold()
        if words.count(word) != 1:
            raise PathError(f"Forth word must have one explicit definition in domain {name}")
        result[name] = {**row, "definitions": words}
    if not result:
        raise PathError("at least one Forth domain is required")
    return result


def _spec(raw, base):
    spec = _object(_json(raw), ("schema_version", "graph", "requirements", "domains", "joint_relations", "archive_sha256"),
                   ("chronicle_activation_height",))
    if type(spec["schema_version"]) is not int or spec["schema_version"] != 1:
        raise PathError("unsupported path spec version")
    _hash(spec["archive_sha256"])
    if "chronicle_activation_height" in spec:
        activation = spec["chronicle_activation_height"]
        if type(activation) is not int or not 0 <= activation < 2**64:
            raise PathError("chronicle_activation_height must be an unsigned 64-bit integer")
    net = parse_net(spec["graph"])
    domains = _domains(spec["domains"], base)
    places = {place.name: place for place in net.places}
    transitions = {transition.name: transition for transition in net.transitions}
    for place in net.places:
        if place.initial not in (0, 1) or place.capacity != 1:
            raise PathError("path replay requires capacity one and zero or one initial token")
        if place.metadata.get("carrier") not in ("utxo", "evidence"):
            raise PathError(f"unknown carrier for place {place.name}")
        if place.metadata["carrier"] == "utxo" and place.initial:
            _outpoint(place.metadata.get("outpoint"))
        if place.metadata["carrier"] == "evidence" and place.initial != 1:
            raise PathError("evidence ports must have an initial reference token")
    initial = [p.metadata["outpoint"] for p in net.places if p.initial and p.metadata["carrier"] == "utxo"]
    if len(initial) != len(set(initial)):
        raise PathError("duplicate initial UTXO outpoint")
    for transition in net.transitions:
        if any(arc.count != 1 for arc in (*transition.inputs, *transition.outputs)):
            raise PathError("path replay supports one token per port")
        if any(places[arc.place].metadata["carrier"] != "utxo" for arc in transition.outputs):
            raise PathError("path replay only produces UTXO places")
        metadata = transition.metadata
        if type(metadata.get("simulation_only", False)) is not bool:
            raise PathError("simulation_only must be boolean")
        refs = _unique_names(metadata.get("domains", []), "transition domain")
        if not refs or any(ref not in domains for ref in refs):
            raise PathError(f"transition {transition.name} has missing domain references")
        if transition.word is None or not any(transition.word.casefold() in domains[ref]["definitions"] for ref in refs):
            raise PathError(f"transition {transition.name} word is not explicitly defined in its domains")
        utxo_ports = {arc.name for arc in transition.inputs if places[arc.place].metadata["carrier"] == "utxo"}
        evidence_ports = {arc.name for arc in transition.inputs if places[arc.place].metadata["carrier"] == "evidence"}
        links = metadata.get("evidence_for", {})
        extra_evidence = set(_unique_names(metadata.get("extra_evidence_ports", []), "extra evidence port"))
        if (not isinstance(links, dict) or set(links) & extra_evidence or set(links) | extra_evidence != evidence_ports
                or any(x not in utxo_ports for x in links.values())):
            raise PathError(f"transition {transition.name} has invalid evidence ports")
        if not metadata.get("simulation_only", False) and (len(links) != len(utxo_ports) or set(links.values()) != utxo_ports):
            raise PathError(f"transition {transition.name} requires one evidence port per UTXO input")
        if not metadata.get("simulation_only", False):
            _name(metadata.get("archive_action"))
            _hash(metadata.get("transaction_id"))
            vins, vouts = metadata.get("input_vins"), metadata.get("output_vouts")
            if not isinstance(vins, dict) or set(vins) != utxo_ports or not isinstance(vouts, dict) or set(vouts) != {x.name for x in transition.outputs}:
                raise PathError("transaction port mapping is incomplete")
            for mapping in (vins, vouts):
                if any(type(v) is not int or v < 0 for v in mapping.values()) or len(set(mapping.values())) != len(mapping):
                    raise PathError("transaction slots must be unique nonnegative integers")
    requirements = _object(spec["requirements"], ("must_visit", "targets"))
    required = [_name(x) for x in _array(requirements["must_visit"])]
    if any(name not in transitions for name in required):
        raise PathError("required transition is not declared")
    for target in _array(requirements["targets"]):
        _object(target, ("place", "outpoint"), ("state",))
        if target["place"] not in places or places[target["place"]].metadata["carrier"] != "utxo":
            raise PathError("target must identify a UTXO place")
        _outpoint(target["outpoint"])
        if "state" in target:
            state = _object(target["state"], ("amount_sats", "lock_sha256"))
            if type(state["amount_sats"]) is not int or not 0 <= state["amount_sats"] <= 2100000000000000:
                raise PathError("target satoshi amount is out of range")
            _hash(state["lock_sha256"])
    if not requirements["targets"]:
        raise PathError("at least one target is required")
    joints = {}
    for joint in _array(spec["joint_relations"]):
        _object(joint, ("id", "transition", "participants", "rules", "inputs", "outputs", "required"))
        jid, tname = _name(joint["id"]), _name(joint["transition"])
        if jid in joints or tname not in transitions or type(joint["required"]) is not bool:
            raise PathError("invalid or duplicate joint relation")
        participants = _unique_names(joint["participants"], "participant")
        if len(participants) < 2 or any(p not in domains for p in participants):
            raise PathError("joint relation needs at least two declared participant domains")
        rules = _array(joint["rules"])
        if {rule.get("domain") for rule in rules if isinstance(rule, dict)} != set(participants) or len(rules) != len(participants):
            raise PathError("each joint participant must supply exactly one rule reference")
        for rule in rules:
            _object(rule, ("domain", "word"))
            if domains[rule["domain"]]["definitions"].count(_name(rule["word"]).casefold()) != 1:
                raise PathError("joint rule word is not uniquely declared by its participant")
        transition = transitions[tname]
        utxo_inputs = {x.name for x in transition.inputs if places[x.place].metadata["carrier"] == "utxo"}
        evidence_inputs = {x.name for x in transition.inputs if places[x.place].metadata["carrier"] == "evidence"}
        for side, ports in (("inputs", utxo_inputs | evidence_inputs),
                            ("outputs", {x.name for x in transition.outputs})):
            names = []
            for item in _array(joint[side]):
                required_fields = ("name", "port", "visibility", "domain", "type") if side == "inputs" else ("name", "port", "visibility", "type")
                _object(item, required_fields)
                names.append(_name(item["name"]))
                if item["port"] not in ports or item["visibility"] not in ("public", "private"):
                    raise PathError("invalid joint input/output binding or visibility")
                if side == "inputs" and item["domain"] not in participants:
                    raise PathError("joint input belongs to an unknown participant")
                if side == "inputs":
                    if item["type"] == "outpoint":
                        if item["port"] not in utxo_inputs or item["visibility"] != "public":
                            raise PathError("on-chain outpoint inputs must be public UTXO ports")
                    elif item["type"] == "bytes":
                        if item["port"] not in evidence_inputs:
                            raise PathError("byte inputs must reference an evidence port")
                    else:
                        raise PathError("unsupported joint input type")
                elif item["type"] != "bytes":
                    raise PathError("this profile supports byte result references")
            if not names or len(names) != len(set(names)):
                raise PathError("joint input/output names must be nonempty and unique")
        joints[jid] = joint
    return spec, net, domains, joints


def _semantic(net):
    places = {place.name: place for place in net.places}
    converted_places = tuple(Place(p.name, "resource" if p.metadata["carrier"] == "utxo" else "evidence", "bytes") for p in net.places)
    converted = []
    for t in net.transitions:
        ins = tuple(Arc(a.name, a.place, "consume" if places[a.place].metadata["carrier"] == "utxo" else "read") for a in t.inputs)
        outs = tuple(Arc(a.name, a.place, "produce") for a in t.outputs)
        identity = sha256(json.dumps({"word": t.word, "domains": t.metadata["domains"]}, sort_keys=True).encode()).hexdigest()
        converted.append(Transition(t.name, t.word, ins, outs, identity))
    return Net(converted_places, tuple(converted))


def _ordered_coverage(required, visited):
    cursor = 0
    for value in visited:
        if cursor < len(required) and value == required[cursor]:
            cursor += 1
    return required[cursor:]


def _archive(path, expected):
    raw = _read(path, 16 * 1024 * 1024)
    if sha256(raw).hexdigest() != expected:
        raise PathError("archive digest does not match the author-supplied spec")
    try:
        with lzma.LZMAFile(BytesIO(raw), "rb") as stream:
            decoded = stream.read(32 * 1024 * 1024 + 1)
    except (lzma.LZMAError, EOFError) as error:
        raise PathError("invalid compressed archive") from error
    if len(decoded) > 32 * 1024 * 1024:
        raise PathError("archive exceeds decompression limit")
    return _json(decoded)


def _register_spent_outpoints(seen, outpoints):
    """Reject input reuse across the selected transactions, not just CPN ports."""
    inputs = list(outpoints)
    current = set(inputs)
    if len(current) != len(inputs):
        raise PathError("transaction consumes a duplicate outpoint")
    if current & seen:
        raise PathError("selected path consumes an outpoint across multiple transactions")
    seen.update(current)


def _replay_scripts(spec, steps, archive_path, tracked_outpoints):
    from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
    from fourthgraph.bsv.differential import is_chain_gang_script_rejection
    from fourthgraph.bsv.transaction import Outpoint, Transaction

    activation = spec["chronicle_activation_height"]
    try:
        metadata = chain_metadata()
        if metadata.get("commit") != CONTEXT_PIN:
            raise ValueError("chain-gang does not match the required pin")
        from fourthgraph.bsv.chain_gang import validate_at_heights
    except Exception as error:
        raise EngineError(f"chain-gang unavailable: {error}") from error
    archive = _archive(archive_path, spec["archive_sha256"])
    results, produced, spent = [], {}, set()
    for row in steps:
        transition, step, values = row["transition"], row["step"], row["values"]
        info = transition.metadata
        if info.get("simulation_only", False):
            raise PathError("simulation-only transition has no transaction to replay")
        packet = archive["actions"][info["archive_action"]]
        tx = Transaction.parse(bytes.fromhex(packet["payment"]["raw"]))
        if tx.txid() != info["transaction_id"]:
            raise PathError("archive transaction does not match declared txid")
        parents = {}
        for parent in packet["parents"]:
            parsed = Transaction.parse(bytes.fromhex(parent["raw"]))
            if parsed.txid_wire() in parents:
                raise PathError("duplicate archived parent transaction")
            parents[parsed.txid_wire()] = (parsed, parent["height"], parent["index"])
        input_outpoints = [Outpoint(item.txid, item.vout).text() for item in tx.inputs]
        _register_spent_outpoints(spent, input_outpoints)
        heights = []
        for item in tx.inputs:
            if item.txid not in parents or item.vout >= len(parents[item.txid][0].outputs):
                raise PathError("actual input parent or output is missing")
            _, height, index = parents[item.txid]
            if (height, index) >= (packet["payment"]["height"], packet["payment"]["index"]):
                raise PathError("parent must precede the payment in the archive")
            heights.append(height)
        if set(parents) != {item.txid for item in tx.inputs}:
            raise PathError("archive has an unrelated parent")
        for port, vin in info["input_vins"].items():
            if vin >= len(input_outpoints) or values[port] != input_outpoints[vin]:
                raise PathError(f"actual prevout mismatch at {transition.name}:{port}")
        mapped_vins = set(info["input_vins"].values())
        for vin, outpoint in enumerate(input_outpoints):
            if vin not in mapped_vins and outpoint in tracked_outpoints:
                raise PathError(f"undeclared spend of CPN outpoint {outpoint} at {transition.name} vin {vin}")
        for port, vout in info["output_vouts"].items():
            if vout >= len(tx.outputs) or step["outputs"][port] != f"{tx.txid()}:{vout}":
                raise PathError(f"actual output mismatch at {transition.name}:{port}")
            produced[step["outputs"][port]] = tx.outputs[vout]
        try:
            validate_at_heights(tx, tuple(x[0] for x in parents.values()),
                                spend_height=packet["payment"]["height"], activation_height=activation,
                                utxo_heights=tuple(heights))
        except Exception as error:
            if is_chain_gang_script_rejection(error):
                raise PathError(f"chain-gang rejected {transition.name}: {error}") from error
            raise EngineError(f"chain-gang verification failed for {transition.name}: {error}") from error
        evidence_by_input = {input_port: evidence_port for evidence_port, input_port in info["evidence_for"].items()}
        bound_inputs = []
        for port, vin in info["input_vins"].items():
            txin = tx.inputs[vin]
            previous = parents[txin.txid][0].outputs[txin.vout]
            bound_inputs.append({"port": port, "vin": vin, "outpoint": values[port],
                                 "evidence_port": evidence_by_input[port],
                                 "amount_sats": previous.value, "lock_sha256": sha256(previous.script).hexdigest()})
        results.append({"transition": transition.name, "txid": tx.txid(), "inputs": len(tx.inputs),
                        "status": "passed", "actual_prevouts_and_parents": "matched", "input_ports": bound_inputs,
                        "output_ports": [{"port": port, "vout": vout, "outpoint": step["outputs"][port]}
                                         for port, vout in info["output_vouts"].items()]})
    checked_targets = []
    for target in spec["requirements"]["targets"]:
        if "state" not in target:
            continue
        output = produced.get(target["outpoint"])
        if output is None:
            raise PathError("target state is not an output of the selected archived path")
        actual = {"amount_sats": output.value, "lock_sha256": sha256(output.script).hexdigest()}
        if actual != target["state"]:
            raise PathError(f"target state differs from actual output at {target['place']}")
        checked_targets.append({"place": target["place"], "outpoint": target["outpoint"],
                                "status": "matched_archived_output", "state": actual})
    return {"status": "passed", "engine": metadata, "transitions": results, "target_states": checked_targets,
            "chronicle_activation_height": activation,
            "scope": "complete input Script replay with archived parent bytes and recorded heights"}


def check(spec_path, candidate_path, *, archive_path=None, mode="scripts", simulate_joint=False, approved_spec_sha256=None):
    raw = _read(spec_path, 1024 * 1024)
    if approved_spec_sha256 is not None and sha256(raw).hexdigest() != _hash(approved_spec_sha256):
        raise PathError("spec digest does not match the approved identity")
    spec, graph, domains, joints = _spec(raw, Path(spec_path).parent)
    candidate_raw = _read(candidate_path, 1024 * 1024)
    candidate = _object(_json(candidate_raw), ("schema_version", "steps", "joint_results"))
    if type(candidate["schema_version"]) is not int or candidate["schema_version"] != 1:
        raise PathError("unsupported candidate version")
    if mode not in ("scripts", "simulate"):
        raise PathError("unsupported verification mode")
    if mode == "scripts" and "chronicle_activation_height" not in spec:
        raise PathError("script replay requires chronicle_activation_height in the author-supplied spec")
    model = _semantic(graph)
    places = {p.name: p for p in graph.places}
    transitions = {t.name: t for t in graph.transitions}
    initial = tuple(Token(p.name, p.name, (p.metadata["outpoint"] if p.metadata["carrier"] == "utxo" else p.name).encode())
                    for p in graph.places if p.initial)
    marking = Marking(initial)
    seen_values = {p.metadata["outpoint"] for p in graph.places if p.initial and p.metadata["carrier"] == "utxo"}
    visited, calls, records = [], set(), []
    for step in _array(candidate["steps"]):
        _object(step, ("transition", "invocation", "outputs", "openings"))
        name, call = _name(step["transition"]), _name(step["invocation"])
        if name not in transitions or call in calls:
            raise PathError("unknown transition or repeated invocation")
        calls.add(call)
        transition = transitions[name]
        selected = {}
        bindings = {}
        for arc in transition.inputs:
            available = [x for x in marking.tokens if x.place == arc.place]
            if len(available) != 1:
                raise PathError(f"transition {name} is not enabled at {arc.name}")
            bindings[arc.name] = available[0].id
            selected[arc.name] = available[0].value.decode()
        if not isinstance(step["outputs"], dict) or set(step["outputs"]) != {a.name for a in transition.outputs}:
            raise PathError("candidate outputs do not match transition ports")
        values = [_outpoint(step["outputs"][a.name]) for a in transition.outputs]
        if len(set(values)) != len(values) or set(values) & seen_values:
            raise PathError("candidate reuses an existing UTXO outpoint")
        seen_values.update(values)
        links = transition.metadata.get("evidence_for", {})
        if not isinstance(step["openings"], dict) or set(step["openings"]) != set(links):
            raise PathError("each evidence port must be supplied exactly once")
        for evidence_port, input_port in links.items():
            opening = _object(step["openings"][evidence_port], ("invocation", "transition", "port", "input_port", "txid", "vin", "outpoint"))
            if type(opening["vin"]) is not int:
                raise PathError("evidence vin must be an integer")
            expected = {"invocation": call, "transition": name, "port": evidence_port, "input_port": input_port,
                        "txid": transition.metadata.get("transaction_id"), "vin": transition.metadata.get("input_vins", {}).get(input_port),
                        "outpoint": selected[input_port]}
            if opening != expected:
                raise PathError(f"evidence binding mismatch for {name}:{evidence_port}")
        output_ids = [f"{call}:{arc.name}" for arc in transition.outputs]
        marking = model.fire(marking, name, bindings, output_ids,
                             lambda _transition, _inputs: tuple(x.encode() for x in values) + (1,))
        for place, count in Counter(token.place for token in marking.tokens).items():
            if count > places[place].capacity:
                raise PathError(f"transition {name} exceeds capacity of place {place}")
        visited.append(name)
        records.append({"transition": transition, "step": step, "values": selected})
    reached = all(any(t.place == x["place"] and t.value.decode() == x["outpoint"] for t in marking.tokens)
                  for x in spec["requirements"]["targets"])
    missing = _ordered_coverage(spec["requirements"]["must_visit"], visited)
    report = {"status": "rejected", "verified": False, "spec_sha256": sha256(raw).hexdigest(),
              "candidate_sha256": sha256(candidate_raw).hexdigest(),
              "path": {"reached": reached, "required_coverage": not missing, "visited": visited, "missing_required": missing,
                       "reference_basis": "caller-supplied references; transaction authentication requires successful Script replay",
                       "target_state": "declared_not_checked" if any("state" in t for t in spec["requirements"]["targets"]) else "outpoint_only",
                       "all_graph_paths_checked": False,
                       "bindings": [{"transition": row["transition"].name, "invocation": row["step"]["invocation"],
                                     "inputs": {arc.name: row["values"][arc.name]
                                                for arc in row["transition"].inputs
                                                if places[arc.place].metadata["carrier"] == "utxo"},
                                     "outputs": row["step"]["outputs"]} for row in records]},
              "forth": {"status": "references_only", "executed": False, "compiled": False,
                        "domains": [{k: v for k, v in row.items() if k != "definitions"} for row in domains.values()]},
              "script": {"status": "not_run"}, "joint": {"status": "not_checked"},
              "not_checked": ["Forth execution", "MPC correctness or privacy", "proof credentials",
                              "block inclusion", "current unspent status", "paths not supplied"]}
    if not reached or missing:
        report["reason"] = "target not reached or required transition sequence not covered"
        return report, 1
    supplied = {}
    for result in _array(candidate["joint_results"]):
        _object(result, ("relation", "invocation", "status", "rules", "inputs", "outputs"))
        jid = _name(result["relation"])
        if jid not in joints or jid in supplied:
            raise PathError("unknown or repeated joint relation result")
        joint = joints[jid]
        if result["status"] != "simulated":
            raise PathError("no joint verification backend exists; only simulated results are accepted")
        matching = [r for r in records if r["transition"].name == joint["transition"] and r["step"]["invocation"] == result["invocation"]]
        if len(matching) != 1:
            raise PathError("joint result is bound to another invocation")
        if result["rules"] != joint["rules"]:
            raise PathError("joint result rule domains or words differ from the author declaration")
        record = matching[0]
        if not isinstance(result["inputs"], dict) or set(result["inputs"]) != {item["name"] for item in joint["inputs"]}:
            raise PathError("joint input names differ from the author declaration")
        for item in joint["inputs"]:
            value = result["inputs"][item["name"]]
            if item["type"] == "outpoint":
                if value != {"domain": item["domain"], "outpoint": record["values"][item["port"]]}:
                    raise PathError("joint result input domain or outpoint mismatch")
            else:
                _object(value, ("domain", "reference_sha256"))
                if value["domain"] != item["domain"]:
                    raise PathError("joint result input domain mismatch")
                _hash(value["reference_sha256"])
        if not isinstance(result["outputs"], dict) or set(result["outputs"]) != {item["name"] for item in joint["outputs"]}:
            raise PathError("joint result input domain or output reference mismatch")
        for item in joint["outputs"]:
            output = _object(result["outputs"][item["name"]], ("outpoint", "value_hex" if item["visibility"] == "public" else "value_sha256"))
            if output["outpoint"] != record["step"]["outputs"][item["port"]]:
                raise PathError("joint result output reference mismatch")
            if item["visibility"] == "public":
                if not isinstance(output["value_hex"], str) or not re.fullmatch(r"(?:[0-9a-f]{2}){1,1024}", output["value_hex"]):
                    raise PathError("joint result must be nonempty lowercase hex bytes")
            else:
                _hash(output["value_sha256"])
        call_identity = sha256(b"4thgraph/simulated-joint/v1\0" + sha256(raw).digest() +
                               json.dumps(result, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()
        supplied[jid] = {"relation": jid, "status": "simulated", "verified": False,
                         "invocation": result["invocation"], "call_sha256": call_identity,
                         "binding": "reference only; no MPC or cryptographic verification",
                         "privacy": "declared, not verified"}
    missing_joint = [jid for jid, joint in joints.items() if joint["required"] and jid not in supplied]
    required_simulated = [jid for jid, joint in joints.items() if joint["required"] and jid in supplied]
    report["joint"] = {"status": "missing" if missing_joint else "simulated" if supplied else "not_supplied",
                       "calls": list(supplied.values()), "required_missing": missing_joint,
                       "verified": False, "backend": "unavailable"}
    if missing_joint:
        report["reason"] = "required joint result is missing"
        return report, 1
    if required_simulated and not simulate_joint:
        report["reason"] = "required joint result is simulated, not verified"
        return report, 1
    if mode == "scripts":
        if archive_path is None:
            raise PathError("script replay requires an archive")
        report["script"] = _replay_scripts(spec, records, archive_path, seen_values)
        if report["script"]["target_states"]:
            report["path"]["target_state"] = "matched_archived_output"
    report["status"] = "simulation_only" if required_simulated or mode == "simulate" else "partial"
    report["verified"] = False
    report["scope"] = "Selected path only; Forth and joint relations were not executed or verified."
    return report, 2 if required_simulated else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="4thgraph cpn verify-path", description=__doc__)
    parser.add_argument("spec", type=Path, help="author's CPN, Forth-domain and acceptance declaration")
    parser.add_argument("candidate", type=Path, help="externally supplied path and evidence references")
    parser.add_argument("--archive", type=Path, help="pinned xz transaction archive")
    parser.add_argument("--spec-sha256", help="locally approved author spec digest")
    parser.add_argument("--mode", choices=("scripts", "simulate"), default="scripts")
    parser.add_argument("--simulate-joint", action="store_true", help="report simulated required joint results (exit 2; never verified)")
    args = parser.parse_args(argv)
    try:
        report, code = check(args.spec, args.candidate, archive_path=args.archive,
                             mode=args.mode, simulate_joint=args.simulate_joint, approved_spec_sha256=args.spec_sha256)
    except EngineError as error:
        report, code = {"status": "engine_error", "reason": str(error), "verified": False}, 2
    except (PathError, SemanticError, CPNError, CompileError, OSError, ImportError, KeyError, TypeError, ValueError, UnicodeError) as error:
        report, code = {"status": "rejected", "reason": str(error), "verified": False}, 1
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return code
