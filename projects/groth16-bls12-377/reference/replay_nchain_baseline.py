"""Measure pinned nChain BLS12-381 scripts for the neutral arity fixture on Genesis."""

import argparse
import json
import os
from pathlib import Path

from replay import PROJECT, digest, replay

from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata

BASELINE = PROJECT.parent / "groth16-bls12-381/versions/v0.13.0/nchain-comparison.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scripts", type=Path, required=True, help="output of prepare_nchain.py")
    parser.add_argument("--fixture", type=Path, required=True, help="BLS12-381 fixture supplied to prepare_nchain.py")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=7)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")

    upstream = json.loads(args.scripts.read_bytes())
    reference = json.loads(BASELINE.read_bytes())
    fixture_bytes = args.fixture.read_bytes()
    fixture = json.loads(fixture_bytes)
    public = [fixture[name]["public"] for name in ("wrap", "other")]
    if (upstream["revision"] != reference["nchain_revision"]
            or upstream["fixture_sha256"] != digest(fixture_bytes)
            or upstream["threshold"] != 6400):
        raise ValueError("nChain scripts do not match the pinned baseline and fixture")
    chain = chain_metadata()
    if chain["commit"] != CONTEXT_PIN:
        raise ValueError(f"replay requires chain-gang pinned to {CONTEXT_PIN}")

    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
    if node.call("getblockcount", []) or node.call("getconnectioncount", []):
        raise ValueError("the replay requires fresh peerless regtest")
    activation = int(os.environ["SCRIPT_LAB_CHRONICLE_HEIGHT"])
    if activation != reference["activation_height"]:
        raise ValueError("run with the original comparison's Genesis Script era")

    replays = {}
    for name, layout in upstream["variants"].items():
        lock = bytes.fromhex(layout["lock"])
        replays[name] = []
        for index, (statement, row) in enumerate(zip(public, layout["statements"], strict=True)):
            result = replay(f"nchain-{name}-{index}", lock, bytes.fromhex(row["witness"]),
                            {"crossed_statement": bytes.fromhex(row["crossed"])}, node, args.samples)
            if result["context"]["spend_height"] >= activation:
                raise ValueError("nChain baseline spend must run under Genesis")
            replays[name].append({"public": statement, **result})

    result = {
        "curve": "BLS12-381", "script_era": "genesis", "public_arity": len(public[0]),
        "nchain_revision": upstream["revision"], "modulo_threshold_bits": upstream["threshold"],
        "public_input_max_multipliers": upstream["public_input_max_multipliers"],
        "fixture_sha256": upstream["fixture_sha256"], "vk_sha256": digest(
            json.dumps(fixture["verification_key"], sort_keys=True, separators=(",", ":")).encode()
        ), "chain_gang": chain, "node_version": node.version, "samples": args.samples, "replays": replays,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(args.output)


if __name__ == "__main__":
    main()
