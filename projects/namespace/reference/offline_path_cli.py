"""Pinned v4 offline Path. Read and write one raw transaction hex per line."""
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


def run(args):
    receipt = json.loads((PROJECT / "docs/offline-auction-five-v4.json").read_bytes())
    policy = compile_profile(load_deploy(PROJECT / "contract/direct-fixed/cases.auction-five-v4.json"))
    path = compile_path(free_output(policy), five=True)
    root = tx.Transaction((tx.Input(b"R"*32, 0),), (path.path(PathState()),))
    if root.txid() != receipt["root"] or policy.deploy_digest.hex() != receipt["issuance"]["profile"]:
        raise ValueError("unexpected deployment")
    if args.action == "path-init":
        return root.serialize().hex()
    label = args.name.removesuffix(".yes")
    if not args.name.endswith(".yes") or not LABEL.fullmatch(label):
        raise ValueError("expected a canonical name under .yes")
    data = sys.stdin.buffer.read(8388609)
    lines = data.splitlines()
    if len(data) > 8388608 or len(lines) > 513 or not lines or lines[0] != root.serialize().hex().encode():
        raise ValueError("expected bounded history from the pinned root")
    controls = {"": (root, 0)}
    frees = {}
    history = [root.serialize().hex()]

    def advance(prefix, char, wasm=None, raw=None):
        parent, index = controls[prefix]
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
        controls[prefix] = (child, len(child.outputs)-2)
        controls[prefix+char] = (child, len(child.outputs)-1)
        if child.outputs[0] == path.free_output:
            frees[prefix+char] = [child.txid(), 0]
        history.append(child.serialize().hex())

    for line in lines[1:]:
        raw = tx.Transaction.parse(bytes.fromhex(line.decode("ascii")))
        if not raw.inputs or not raw.outputs or raw.serialize().hex().encode() != line:
            raise ValueError("invalid raw Path transaction")
        name = path.state(raw.outputs[-1]).prefix.decode("ascii")
        if not name or name[:-1] not in controls:
            raise ValueError("missing Path parent")
        advance(name[:-1], name[-1], raw=raw)
    if args.action == "path-query":
        pointer = controls.get(label)
        return json.dumps(dict(root=root.txid(), name=args.name, control=[pointer[0].txid(), pointer[1]] if pointer else None,
                               created_free=frees.get(label), chain_verified=False, currentness="unknown"))
    missing = [i for i in range(len(label)) if label[:i+1] not in controls]
    if len(history) + len(missing) > 513:
        raise ValueError("offline history limit")
    if missing:
        with TemporaryDirectory() as directory:
            package = Path(directory) / "package"
            digest = build(PROJECT.parents[1], package, five=True)["package"]["sha256"]
            wasm = CharacterPathWasm(package / "manifest.json", digest, path)
            for i in missing:
                advance(label[:i], label[i], wasm=wasm)
    result = "\n".join(history)
    if len(result) + 1 > 8388608:
        raise ValueError("offline byte limit")
    return result


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("path-init")
    for action in ("path-expand", "path-query"):
        actions.add_parser(action).add_argument("name")
    try:
        print(run(parser.parse_args(argv)))
    except (ValueError, vm.ScriptError) as exc:
        parser.error(str(exc))
