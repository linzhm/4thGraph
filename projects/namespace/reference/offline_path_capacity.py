"""Size a single branch and extrapolate, without funding signatures or a node."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from build_character_path import build
from namespace_project.path import ALPHABET, PathState, compile_path, script, tx
from namespace_project.path_wasm import CharacterPathWasm
from namespace_project.root import compile_root
from namespace_project.direct_fixed_delivery import free_output
from namespace_project.direct_fixed_source import compile_profile, load_deploy

PROJECT = Path(__file__).resolve().parents[1]


def sample(path, wasm=None):
    parent = tx.Transaction((tx.Input(b"R"*32, 0),), (path.path(PathState()),))
    sponsor = tx.Transaction((tx.Input(b"S"*32, 0),), (tx.Output(30000, b"\x51"),)*5)
    sizes = {}
    index = 0
    for depth, letter in enumerate("money", 1):
        for char in (letter, "-") if depth > 1 else (letter,):
            child = path.candidate(parent, index, sponsor, depth-1, char)
            ordinal = ALPHABET.index(ord(char))
            image = tx.preimage_forkid(child, 0, path.path_amount, path.code, 0x41)
            free = b"" if char == "-" else path.free_output.serialize()
            witness = (script.push(child.inputs[1].outpoint()) + script.number(ordinal)
                       + script.push(free) + script.push(image))
            if wasm:
                req = wasm.request(parent, sponsor, child, char, 1, 30000)
                prepared = wasm.prepare(req, parent, sponsor, child)
                assert wasm.witness(req, prepared) == witness
                if depth == 1:
                    for bad in (replace(child, outputs=child.outputs[1:]),
                                replace(child, outputs=child.outputs + child.outputs[-1:]),
                                replace(child, inputs=child.inputs + (tx.Input(b"X"*32, 0),))):
                        request = wasm.request(parent, sponsor, bad, char, 1, 30000)
                        assert wasm.host.call("prepare_spend", request)["status"] != "Prepared"
            sizes[depth, char == "-"] = (len(child.serialize()), len(child.with_script(0, witness).serialize()))
            if char == letter:
                next_parent = child
        parent, index = next_parent, 2
    assert path.state(parent.outputs[index]).prefix == b"money"
    # Only y needs a two-byte ordinal in this branch.
    assert [ALPHABET.index(ord(c)) for c in "money"] == [12, 14, 13, 4, 24]
    totals = [0, 0]
    nodes = frees = 0
    for d in range(1, 5):
        parents = 1 if d == 1 else 36 * 37**(d-2)
        for dash, count in ((False, 36), (True, int(d > 1))):
            if not count:
                continue
            nodes += parents * count
            frees += parents * count * (not dash)
            raw, partial = sizes[d, dash]
            totals[0] += parents * count * raw
            totals[1] += parents * (count * partial + (0 if dash else 19))
    for name in ("money", "a---a"):
        state = PathState()
        for c in name:
            _, _, state = state.expand(c)
        sample_sizes = [sum(sizes[d, c == "-"][i] for d, c in enumerate(name, 1)) for i in range(2)]
        if name == "a---a":
            sample_sizes[1] -= 1  # final a instead of y
        print(name, sample_sizes)
    print("nodes, Free, totals, depth samples", nodes, frees, totals, sizes)


if __name__ == "__main__":
    profile = load_deploy(PROJECT / "contract/direct-fixed/cases.deploy-v1.json")
    sample(compile_path(free_output(compile_profile(profile))))
    cfg = json.loads((PROJECT / "contract/character-path/cases.json").read_bytes())
    root = compile_root(chain_id=bytes.fromhex(cfg["chain_id"]), payout_hash=bytes.fromhex(cfg["payout_hash"]))
    path = compile_path(tx.Output(root.pair.credential_amount, root.free_lock), path_amount=cfg["path_amount"])
    with TemporaryDirectory() as tmp:
        package = Path(tmp) / "package"
        digest = build(PROJECT.parents[1], package)["package"]["sha256"]
        sample(path, CharacterPathWasm(package / "manifest.json", digest, path))
