"""Reproduce the stock 4thGraph PELS boundaries on synthetic local transactions."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys

from chain_gang_check import run


ROOT = Path(__file__).resolve().parents[1]


def probe(checkout):
    sys.path.insert(0, str(ROOT / "python"))
    from yns_fourthgraph import FOURTHGRAPH_REVISION, _backend

    transaction, _ = _backend(checkout)

    from fourthgraph.compiler.source import CompileError, SourceCompiler
    from fourthgraph.workflow.pels import assemble_pels, compile_pels
    from fourthgraph.workflow.protocol import build_artifact

    source = subprocess.check_output(
        ["git", "-C", str(checkout), "show",
         f"{FOURTHGRAPH_REVISION}:projects/workflow-examples/pels-settle.fth"],
        text=True,
    )

    def compile(source_text):
        program = SourceCompiler(source_text, bindings={"recipient-lock": b"\x51"})
        built = compile_pels(program.words["settle"].pels, "bip143-v1", "bip143")
        return build_artifact(built, source_text.encode())

    artifact = compile(source)
    funded_source = source.replace("1 inputs= verify", "2 inputs= verify", 1)
    if funded_source == source:
        raise ValueError("upstream fixture does not contain the expected input-count rule")
    try:
        compile(funded_source)
    except CompileError as error:
        funded_compile_error = str(error)
    else:
        raise ValueError("stock funded settlement compiled; update the capability assessment")

    outputs = tuple(
        transaction.Output(item["satoshis"], bytes.fromhex(item["script_hex"]))
        for item in artifact["constraints"]["outputs"]
    )
    parent = transaction.Transaction(
        (transaction.Input(bytes(32), 0),),
        (transaction.Output(11_000, bytes.fromhex(artifact["script_hex"])),),
    )
    locktime = artifact["constraints"]["locktime"]
    candidate = transaction.Transaction(
        (transaction.Input(parent.txid_wire(), 0, sequence=0xFFFFFFFE),),
        outputs,
        version=1,
        locktime=locktime,
    )
    assembled, _ = assemble_pels(artifact, parent, candidate)
    final_candidate = replace(
        candidate, inputs=(replace(candidate.inputs[0], sequence=0xFFFFFFFF),)
    )
    stock_all_final, _ = assemble_pels(artifact, parent, final_candidate)
    bad_payout = replace(assembled, outputs=(replace(outputs[0], value=9_999), outputs[1]))

    def case(name, tx, height, script, height_status):
        return {
            "id": name,
            "request": {
                "schema": "4thgraph.spend-request/1",
                "transaction_hex": tx.serialize().hex(),
                "parents": [parent.serialize().hex()],
                "utxo_heights": [3],
                "spend_height": height,
                "activation_height": 2,
            },
            "expect": {"script": script, "height": height_status},
        }

    result = run({
        "schema": "yns.chain-gang-cases/1",
        "cases": [
            case("stock_mature_payment", assembled, locktime + 1, "accepted", "accepted"),
            case("stock_changed_payout", bad_payout, locktime + 1, "rejected", "accepted"),
            case("stock_before_effective_height", assembled, locktime, "accepted", "rejected"),
            case("stock_final_sequence_at_early_height", stock_all_final, locktime, "accepted", "accepted"),
        ],
    })
    return {
        "fourthgraph_revision": FOURTHGRAPH_REVISION,
        "stock_lock_bytes": artifact["script_bytes"],
        "two_input_compilation": {"status": "rejected", "diagnostic": funded_compile_error},
        "spend_cases": result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", default=os.environ.get("YNS_4THGRAPH_CHECKOUT"), type=Path)
    args = parser.parse_args()
    if not args.fourthgraph:
        parser.error("supply --fourthgraph or YNS_4THGRAPH_CHECKOUT")
    try:
        result = probe(args.fourthgraph)
    except (OSError, TypeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(not result["spend_cases"]["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
