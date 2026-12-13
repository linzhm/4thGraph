"""Replay literal and reconstructed 2×2 OTDA payments with the same keys and fees."""

import argparse
from dataclasses import replace
from functools import partial
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmark_adapter import coin
from fourthgraph.wallet.ml_dsa.fips204 import PARAMETER_SETS
from fourthgraph.wallet.ml_dsa.payment import authorization
from fourthgraph.benchmark.admission import admission_case
from fourthgraph.benchmark.cases import Template, batch
from fourthgraph.benchmark.run import dump_json
from fourthgraph.benchmark.validation import Node, chain_metadata, measure_leg
from fourthgraph.bsv.evaluate import evaluate


FLAG = 0x61
# Both encodings have enough fee for the node's mining floor.
FUNDED_SPEND_FEE = 1_500_000


def compare(node, scratch, *, funded):
    cases = {}
    for parameters in PARAMETER_SETS:
        name = f"pure-{parameters.name.lower()}"
        label = f"ml-dsa/{name}/61/batch/2x2"
        templates = {
            "literal": Template(partial(coin, parameters=parameters, compress_otda=False)),
            "reconstructed": Template(partial(coin, parameters=parameters)),
        }
        if funded:
            cases[name] = {
                encoding: admission_case(node, template, f"ml-dsa/{name}/61/funded", FLAG, scratch,
                                         turnover=True, spend_fee=FUNDED_SPEND_FEE)
                for encoding, template in templates.items()
            }
            compact = cases[name]["reconstructed"]
            if not all(compact.get(leg, {}).get("mined") for leg in ("funding", "turnover", "exit")):
                raise ValueError(f"reconstructed {name} did not complete the funded replay")
            continue
        literal, rebuilt = (batch(template, FLAG, (2, 2), label, scratch) for template in templates.values())
        comparable = rebuilt.tx
        for index, (literal_input, rebuilt_input) in enumerate(zip(literal.tx.inputs, rebuilt.tx.inputs, strict=True)):
            value = literal.parents[index].outputs[literal_input.vout].value
            auth = authorization(literal.tx, index, value, FLAG)
            rebuilt_stack = evaluate(rebuilt_input.script)
            if rebuilt_stack != evaluate(literal_input.script):
                raise ValueError("reconstructed witness changed the original stack")
            if rebuilt_stack[0][0] != auth.preimage:
                raise ValueError("witness does not provide the native OTDA preimage")
            comparable = comparable.with_script(index, literal_input.script)
        if comparable != literal.tx or literal.parents != rebuilt.parents:
            raise ValueError("payment intent differs between the encodings")
        rows = {
            "literal": measure_leg(literal, node, check_control=True),
            "reconstructed": measure_leg(rebuilt, node, check_control=True),
        }
        if rows["reconstructed"]["transaction_bytes"] >= rows["literal"]["transaction_bytes"]:
            raise ValueError("reconstruction did not reduce the payment size")
        cases[name] = rows
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--funded", action="store_true")
    args = parser.parse_args()
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
    if args.funded:
        if node.call("getconnectioncount", []) != 0:
            parser.error("funded replay requires a peerless regtest node")
        if node.call("getblockcount", []) == 0:
            node.call("generate", [101])
    with TemporaryDirectory(prefix="ml-dsa-otda-") as directory:
        cases = compare(node, Path(directory), funded=args.funded)
    report = {
        "bsv_node_version": node.version,
        "chain_gang": chain_metadata(),
        "sighash": f"0x{FLAG:02x}",
        "profile": os.environ["SCRIPT_LAB_REGTEST_PROFILE"],
        "funded_spend_fee_sats": FUNDED_SPEND_FEE if args.funded else None,
        "templates": cases,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    dump_json(args.output, report)


if __name__ == "__main__":
    main()
