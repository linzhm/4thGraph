"""Pinned v4/v9 offline Path. Read and write one raw transaction hex per line."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from bsv_zone_io import LABEL
from build_character_path import build
from namespace_project.direct_fixed_delivery import free_output
from namespace_project.direct_fixed_source import compile_profile, load_deploy
from namespace_project.path import PathState, compile_path, tx
from namespace_project.path_wasm import CharacterPathWasm
from offline_five import path_witness, verify_input, vm

PROJECT = Path(__file__).resolve().parents[1]


def funding(parent, index):
    # One unique synthetic sponsor per consumed Path. No keys or external coins.
    seed = tx.hash256(tx.Input(parent.txid_wire(), index).outpoint())
    return tx.Transaction((tx.Input(seed, 0),), (tx.Output(30000, b"\x51"),))


def checked_edge(path, parent, index, char, *, wasm=None, raw=None):
    sponsor = funding(parent, index)
    candidate = path.candidate(parent, index, sponsor, 0, char)
    if wasm:
        request = wasm.request(parent, sponsor, candidate, char, 1, 30000)
        witness = wasm.witness(request, wasm.prepare(request, parent, sponsor, candidate))
    else:
        witness = path_witness(path, parent, index, candidate, char)
    child = candidate.with_script(0, witness)
    if raw is not None and raw != child:
        raise ValueError("unexpected Path transaction")
    verify_input(child, parent.outputs[index], path.code, witness)
    return child


def run(args, *, data=None, structured=False):
    opening = args.action == "path-open"
    v9 = opening or args.v9
    version = "raises-five-v9" if v9 else "auction-five-v4"
    receipt = json.loads((PROJECT / f"docs/offline-{version}.json").read_bytes())
    deploy = load_deploy(PROJECT / f"contract/direct-fixed/cases.{version}.json")
    policy = compile_profile(deploy)
    path = compile_path(free_output(policy), five=True)
    root = tx.Transaction((tx.Input(b"R"*32, 0),), (path.path(PathState()),))
    if root.txid() != receipt["root"] or (not v9 and policy.deploy_digest.hex() != receipt["issuance"]["profile"]):
        raise ValueError("unexpected deployment")
    if args.action == "path-init":
        return root.serialize().hex()
    terminal = v9 and args.name.endswith(".")
    if v9:
        label = args.name.removesuffix(".")
        if (not LABEL.fullmatch(label) or (opening and (not terminal or len(label) < 5))
                or (terminal and args.action == "path-expand")):
            raise ValueError("expected canonical control or 5+ terminal ending in a dot for OPEN")
    else:
        label = args.name.removesuffix(".yes")
        if not args.name.endswith(".yes") or not LABEL.fullmatch(label):
            raise ValueError("expected a canonical name under .yes")
    if data is None:
        data = sys.stdin.buffer.read(8388609)
    lines = data.splitlines()
    if len(data) > 8388608 or len(lines) > 513 or not lines or lines[0] != root.serialize().hex().encode():
        raise ValueError("expected bounded history from the pinned root")
    controls = {"": (root, 0)}
    frees = {}
    terminals = {}
    heads = {}
    consumed = set()
    plan = []

    def track(name, role, transaction):
        terminals[name] = (role, transaction)
        heads[(transaction.txid_wire(), 0)] = name
    history = [root.serialize().hex()]

    def advance(prefix, char, wasm=None, raw=None):
        parent, index = controls[prefix]
        child = checked_edge(path, parent, index, char, wasm=wasm, raw=raw)
        controls[prefix] = (child, len(child.outputs)-2)
        controls[prefix+char] = (child, len(child.outputs)-1)
        if child.outputs[0] == path.free_output:
            track(prefix+char, "free", child)
            frees[prefix+char] = [child.txid(), 0]
        history.append(child.serialize().hex())
        if raw is None:
            plan.append(dict(action="EXPAND", control=prefix+char, txid=child.txid(), line=len(history),
                             spent_control=[parent.txid(), index], parent_successor=[child.txid(), len(child.outputs)-2],
                             child_control=[child.txid(), len(child.outputs)-1], created_free=frees.get(prefix+char)))

    for line in lines[1:]:
        raw = tx.Transaction.parse(bytes.fromhex(line.decode("ascii")))
        if not raw.inputs or not raw.outputs or raw.serialize().hex().encode() != line:
            raise ValueError("invalid raw Path transaction")
        point = raw.inputs[0].txid, raw.inputs[0].vout
        if point in consumed:
            raise ValueError("terminal outpoint already consumed in this history")
        if v9 and point in heads:
            consumed.add(point)
            from offline_path_terminal import replay
            name = heads.pop(point)
            role, previous = terminals[name]
            track(name, replay(policy, role, previous, raw), raw)
            history.append(line.decode())
            continue
        name = path.state(raw.outputs[-1]).prefix.decode("ascii")
        if not name or name[:-1] not in controls:
            raise ValueError("missing Path parent")
        advance(name[:-1], name[-1], raw=raw)
    if args.action == "path-query":
        pointer = controls.get(label)
        if v9:
            result = dict(root=root.txid(), name=args.name, chain_verified=False, currentness="unknown")
            if terminal:
                role, head = terminals.get(label, ("absent", None))
                result.update(role=role, outpoint=[head.txid(), 0] if head else None)
                if structured and role == "opened":
                    from namespace_project.direct_fixed_bid import _pair_state
                    state, quote, gate = _pair_state(head, policy)
                    result.update(quote_sats=quote, gate=gate, leader=state[33:53].hex())
                if role == "lease":
                    from namespace_project.direct_fixed_lease import lease_state
                    state = lease_state(policy, head.outputs[0])
                    result.update(owner=state.owner.hex(), zone=state.zone.hex(), origin=state.round_id.hex())
            else:
                result.update(role="control", outpoint=[pointer[0].txid(), pointer[1]] if pointer else None)
            return json.dumps(result)
        return json.dumps(dict(root=root.txid(), name=args.name, control=[pointer[0].txid(), pointer[1]] if pointer else None,
                               created_free=frees.get(label), chain_verified=False, currentness="unknown"))
    missing = [i for i in range(len(label)) if label[:i+1] not in controls]
    deepest = label[:len(label)-len(missing)]
    need_open = opening and terminals.get(label, ("free",))[0] == "free"
    if len(history) + len(missing) + int(need_open) > 513:
        raise ValueError("offline history limit")
    if missing:
        with TemporaryDirectory() as directory:
            package = Path(directory) / "package"
            digest = build(PROJECT.parents[1], package, five=True, v9=v9)["package"]["sha256"]
            wasm = CharacterPathWasm(package / "manifest.json", digest, path)
            for i in missing:
                advance(label[:i], label[i], wasm=wasm)
    if need_open:
        from offline_path_terminal import plan_open
        with TemporaryDirectory() as directory:
            opened = plan_open(PROJECT, Path(directory)/"auction", deploy, policy, terminals[label][1], args)
        history.append(opened.serialize().hex())
        track(label, "opened", opened)
        plan.append(dict(action="OPEN", terminal=args.name, txid=opened.txid(), line=len(history),
                         spent_free=frees[label], preserved_control=[controls[label][0].txid(), controls[label][1]]))
    result = "\n".join(history)
    if len(result) + 1 > 8388608:
        raise ValueError("offline byte limit")
    if structured:
        result = dict(root=root.txid(), deepest=deepest, plan=plan, history=result,
                      role=terminals[label][0] if opening else "control")
        if need_open:
            from namespace_project.direct_fixed_bid import _encode_table, _pair_state
            state, amount, gate = _pair_state(opened, policy)
            result.update(table=_encode_table([(state[33:53], amount)]).hex(), quote_sats=amount, gate=gate)
        return result
    if opening:
        print(json.dumps(dict(root=root.txid(), deepest=deepest, terminal=args.name, role=terminals[label][0],
                              plan=plan, chain_verified=False, currentness="unknown")), file=sys.stderr)
    return result


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("path-init", "path-expand", "path-query"):
        sub = actions.add_parser(action)
        sub.add_argument("--v9", action="store_true")
        if action != "path-init":
            sub.add_argument("name")
    sub = actions.add_parser("path-open", help="extend v9 controls and open a 5+ terminal, plan on stderr")
    sub.add_argument("name")
    sub.add_argument("--bidder", required=True, help="synthetic HASH160 hex")
    sub.add_argument("--zone", required=True, help="Zone root hex")
    sub.add_argument("--quote", required=True, type=int)
    sub.add_argument("--gate", required=True, type=int, help="absolute fixture gate")
    try:
        print(run(parser.parse_args(argv)))
    except (ValueError, vm.ScriptError) as exc:
        parser.error(str(exc))
