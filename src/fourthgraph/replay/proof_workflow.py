"""Replay a selected CPN evidence plan on regtest or with synthetic funding."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from fourthgraph.benchmark.cases import synthetic_parent
from fourthgraph.benchmark.validation import ACTIVATION_HEIGHT, CONTEXT_PIN, UTXO_HEIGHT, Node, chain_metadata
from fourthgraph.compiler.source import SourceCompiler
from fourthgraph.replay.cpn_receipt import _check_scripts
from fourthgraph.replay.cpn_start import fixed_synthetic_parent, load_starting_fixture
from fourthgraph.replay.workflow import SOURCE, Replay, TestKeys
from fourthgraph.workflow.proof_planner import compile_evidence_plans, rebuild_candidate


class SyntheticReplay(Replay):
    """Assemble test-only transactions and validate them using provided parents."""

    def __init__(self, target):
        super().__init__(None, 1, target, ACTIVATION_HEIGHT)
        self.heights = {}

    def bootstrap(self, fixture, build):
        parent = synthetic_parent("cpn/synthetic-bootstrap", SOURCE)
        if fixture is not None:
            context = dict(spend_height=UTXO_HEIGHT + 1, activation_height=self.activation_height,
                           utxo_heights=[UTXO_HEIGHT])
            parent = fixed_synthetic_parent(fixture, parent, context, build)
        self.heights[parent.txid_wire()] = UTXO_HEIGHT
        return parent

    def record(self, tx, previous, *, expected=True):
        parents = tuple(utxo.parent for utxo in previous)
        heights = tuple(self.heights[parent.txid_wire()] for parent in parents)
        context = dict(spend_height=max(heights) + 1, activation_height=self.activation_height, utxo_heights=heights)
        error = _check_scripts(tx, parents, context, expected=expected)
        if expected:
            self.heights[tx.txid_wire()] = context["spend_height"]
        raw = tx.serialize()
        return {"txid": tx.txid(), "raw": raw.hex(), "transaction_version": tx.version, "bytes": len(raw),
                "previous": [utxo.outpoint.text() for utxo in previous], "validation_context": context,
                "chain_gang": {"transaction": expected, "error": error}}


def main(argv=None):
    cli = argparse.ArgumentParser(prog="4thgraph cpn replay", description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--candidate", required=True)
    cli.add_argument("--backend-catalog", type=Path)
    cli.add_argument("--synthetic", action="store_true", help="validate Script offline using synthetic funding and test keys")
    cli.add_argument("--starting-fixture", type=Path, help="require the recorded synthetic funding and rule context")
    state = cli.add_mutually_exclusive_group(required=True)
    state.add_argument("--current", type=int)
    state.add_argument("--report", type=Path, help="rebuild the exact candidate in this compiler report")
    cli.add_argument("--witness", metavar="NAME=UINT32", action="append", default=[])
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args(argv)
    if args.starting_fixture and not args.synthetic:
        cli.error("--starting-fixture requires --synthetic")
    try:
        witnesses = {}
        for item in args.witness:
            name, value = item.split("=", 1)
            if name in witnesses:
                raise ValueError(f"duplicate witness {name!r}")
            witnesses[name] = int(value)
        chain = chain_metadata()
        if chain["commit"] != CONTEXT_PIN:
            raise ValueError("the replay requires the pinned height-aware chain-gang")
        keys = TestKeys().public
        frontend = SourceCompiler(args.source.read_text(), source_path=args.source)
        with TemporaryDirectory(prefix="4thgraph-proof-workflow-") as scratch:
            if args.report:
                contract, artifact = rebuild_candidate(frontend, json.loads(args.report.read_text()),
                                                       args.candidate, scratch, args.backend_catalog)
                if any(keys.get(role) != key for role, key in contract.keys.items()):
                    raise ValueError("replay requires deterministic test keys for all roles")
            else:
                layout, _, _ = args.candidate.partition("/")
                contract, artifact = compile_evidence_plans(
                    frontend, keys, args.current, scratch, mode="auto" if layout == "path" else layout,
                    target="both", optimization="stack", objective="path-bytes", available_authorizers=None,
                    sighash_family="bip143", catalog=args.backend_catalog, selected=args.candidate)
            if args.synthetic:
                if contract.proof or contract.first_proof:
                    raise ValueError("synthetic replay requires a Script-only candidate")
                replay = SyntheticReplay(contract.target)
                fixture = load_starting_fixture(args.starting_fixture) if args.starting_fixture else None
                bootstrap = replay.bootstrap(fixture, artifact)
                height = UTXO_HEIGHT
                evidence = {"evidence_scope": "synthetic"}
            else:
                node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
                if node.call("getconnectioncount", []) != 0:
                    raise ValueError("funded CPN replay requires a peerless regtest node")
                replay = Replay(node, 1, contract.target, int(os.environ["SCRIPT_LAB_CHRONICLE_HEIGHT"]),
                                script_timeout_us=2_000_000)
                bootstrap = replay.fund(1)
                height = replay.traces[bootstrap.txid()]["height"]
                evidence = {"bsv_node_version": node.version, "profile": os.environ["SCRIPT_LAB_REGTEST_PROFILE"]}
            parent, funding = replay.deploy(contract, bootstrap, 0)
            completed = {"deploy": parent}
            spends, rejections = [], {}
            for step in contract.plan.templates:
                started = perf_counter()
                draft = contract.prepare(step.name, completed, witnesses=witnesses)
                preparation_s = perf_counter() - started
                if len(draft.tx.outputs) == 2:
                    modified = replace(draft, tx=replace(draft.tx, outputs=draft.tx.outputs[::-1]))
                    rejections["reordered_outputs"] = {"step": step.name, **replay.record(
                        replay.sign(modified), modified.previous, expected=False)}
                tx = replay.sign(draft)
                spends.append({"step": step.name, **replay.record_step(draft, tx), "preparation_seconds": preparation_s})
                completed[step.name] = tx
            document = {
                "schema_version": 1, "build": artifact, "chain_gang": chain, **evidence,
                "bootstrap": {"raw": bootstrap.serialize().hex(), "height": height},
                "deployment": funding, "spends": spends, "rejections": rejections,
                "measured_path_bytes": sum(row["bytes"] for row in (funding, *spends)),
            }
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(document, indent=2) + "\n")
    except (ImportError, IndexError, KeyError, OSError, TypeError, ValueError) as error:
        cli.error(str(error))
    print(args.output)


if __name__ == "__main__":
    main()
