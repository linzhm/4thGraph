"""Replay WASM-produced Path witnesses on BSV; no broadcast or chain claims."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from build_character_path import build
from namespace_project.path import PathState, tx
from namespace_project.path_wasm import CharacterPathWasm
from test_character_path import sample
from verify_character_path_node import sponsor
from verify_node import FLAGS, IMAGE, NODE_ARGS, node

ROOT = Path(__file__).resolve().parents[3]


def main():
    _, path = sample()
    with TemporaryDirectory(prefix="yns-path-wasm-node-") as folder:
        package = Path(folder) / "package"
        digest = build(ROOT, package)["package"]["sha256"]
        wasm = CharacterPathWasm(package / "manifest.json", digest, path)
        parent = tx.Transaction((tx.Input(bytes([1]) * 32, 0),), (path.path(PathState()),))
        funding, signer = sponsor(10)
        candidate = path.candidate(parent, 0, funding, 0, "m")
        signed = wasm.sign(candidate, parent, funding, "m", signer, min_fee=1, max_fee=30000)
        next_funding, next_signer = sponsor(11)
        next_candidate = path.candidate(signed, 2, next_funding, 0, "o")
        child = wasm.sign(next_candidate, signed, next_funding, "o", next_signer, min_fee=1, max_fee=30000)
        # This long state is deliberately synthetic; its full ancestry is not proved.
        long_parent = tx.Transaction((tx.Input(bytes([2]) * 32, 0),), (path.path(PathState(b"a" * 39)),))
        long_funding, long_signer = sponsor(12)
        long_candidate = path.candidate(long_parent, 0, long_funding, 0, "b")
        long_signed = wasm.sign(long_candidate, long_parent, long_funding, "b", long_signer, min_fee=1, max_fee=30000)
        variants = (("wasm_m", signed, parent, funding, ("ok", "ok")),
                    ("wasm_mo", child, signed, next_funding, ("ok", "ok")),
                    ("wasm_pushdata1_synthetic", long_signed, long_parent, long_funding, ("ok", "ok")),
                    ("missing_funding_signature", signed.with_script(1, b""), parent, funding, ("ok", "error")))
        results = []
        with node(Path(folder).resolve()) as (rpc, version):
            for name, operation, previous, source, expected in variants:
                payload = []
                for index, (item, prev) in enumerate(zip(operation.inputs, (previous, source), strict=True)):
                    if item.txid != prev.txid_wire() or item.vout >= len(prev.outputs):
                        raise ValueError("actual prevout mismatch")
                    out = prev.outputs[item.vout]
                    payload.append({"tx": operation.serialize().hex(), "n": index, "flags": FLAGS,
                                    "reportflags": True,
                                    "txo": {"lock": out.script.hex(), "value": out.value, "height": 2}})
                request = json.dumps(payload, separators=(",", ":")) + "\nfalse\n5000\n"
                raw = subprocess.run(["container", "exec", "--interactive", rpc.container_id, "bitcoin-cli",
                                      "-regtest", "-datadir=/data", "-stdin", "verifyscript"],
                                     input=request, text=True, capture_output=True, check=True, timeout=90).stdout
                outcome = json.loads(raw)
                if tuple(x.get("result") for x in outcome) != expected or any(x.get("flags") != FLAGS for x in outcome):
                    raise ValueError(f"{name}: unexpected script verdict {outcome}")
                results.append({"case": name, "bytes": len(operation.serialize()), "inputs": outcome})
        print(json.dumps({"status": "pass", "node": version, "image": IMAGE, "node_arguments": NODE_ARGS,
                          "scope": "WASM witnesses with synthetic explicit prevouts; no broadcast or mining",
                          "results": results}, sort_keys=True))


if __name__ == "__main__":
    main()
