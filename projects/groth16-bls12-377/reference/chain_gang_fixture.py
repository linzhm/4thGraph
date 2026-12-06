"""Build or independently replay a fixed-VK acceptance archive of raw BSV transactions."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata, timed
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.transaction import Transaction

PROJECT = Path(__file__).resolve().parents[1]
VERSIONS = PROJECT / "versions"
ARCHIVE = VERSIONS / "v0.6.0/chain-gang-acceptance.zip"
DISABLED_OPCODE = "Error evaluating the script `disabled pre-Chronicle opcode`"


def encode_json(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


class Corpus:
    def __init__(self):
        self.cases = []
        self.transactions = {}
        self.suites = {}
        self.first = {}

    def add(self, suite, label, parent, spend, context, expected, *, rejection=None):
        for tx in (parent, spend):
            self.transactions[tx.txid()] = tx.serialize()
        self.cases.append({
            "id": f"{suite}/{label}", "suite": suite, "parent_txid": parent.txid(), "spend_txid": spend.txid(),
            "context": context, "expected": expected, "rejection": rejection,
        })

    def capture(self, suite, *, include_legacy=False):
        def record(label, parent, draft, context, unlock, controls):
            if label == "377-fixed-statement" and not include_legacy:
                return
            self.add(suite, f"{label}/accepted", parent, draft.with_script(0, unlock), context, True)
            for name, witness in sorted(controls.items()):
                self.add(suite, f"{label}/{name}", parent, draft.with_script(0, witness), context, False)
            if label == "377-fixed-vk-first":
                self.first[suite] = parent, draft, context, unlock
        return record

    def write(self, archive):
        ids = [case["id"] for case in self.cases]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate acceptance case ID")
        manifest = {
            "schema_version": 1, "chain_gang_commit": CONTEXT_PIN, "mode": "consensus",
            "funding": "synthetic previous outputs for offline full-input validation",
            "suites": self.suites, "cases": self.cases,
        }
        with ZipFile(archive, "w") as out:
            def write(name, raw):
                member = ZipInfo(name)
                member.compress_type = ZIP_DEFLATED
                out.writestr(member, raw)

            write("manifest.json", encode_json(manifest))
            for txid, raw in sorted(self.transactions.items()):
                write(f"transactions/{txid}.bin", raw)


def build_fixture(output, edge_fixture, scripts, nchain_fixture):
    from replay_nchain_baseline import run as replay_nchain
    from replay_public import run as replay_public
    from fourthgraph.verification.bls12377.build import PUBLIC_BASELINE, PUBLIC_FUSED, PUBLIC_PLANS
    from fourthgraph.verification.bls12377.field import R

    edge = json.loads(edge_fixture.read_bytes())["bls12_377"]["target"]["public"]
    if len(edge) != 8 or edge[:2] != ["0", str(R - 1)]:
        raise ValueError("expected a real eight-input edge fixture with 0 and Fr−1")
    corpus = Corpus()
    inputs = [(1, VERSIONS / "v0.1.0/fixture.json", PUBLIC_PLANS),
              (5, VERSIONS / "v0.5.0/arity-evidence/five-input-fixture.json", PUBLIC_PLANS),
              (8, edge_fixture, (PUBLIC_FUSED,))]
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        directory = Path(directory)
        for arity, fixture, plans in inputs:
            baseline_witnesses = None
            for plan in plans:
                suite = f"377-{arity}-{plan}"
                report = replay_public(fixture, directory / suite, None, 0, plan=plan, project_abi=False,
                                       capture=corpus.capture(suite, include_legacy=plan == PUBLIC_BASELINE))
                if report["template"]["public_arity"] != arity:
                    raise ValueError(f"unexpected fixture arity for {suite}")
                witnesses = [row["accepted"]["witness_sha256"] for row in report["statements"]]
                if baseline_witnesses is None:
                    baseline_witnesses = witnesses
                if witnesses != baseline_witnesses:
                    raise ValueError(f"the replacement changed witness bytes for {suite}")
                corpus.suites[suite] = {
                    "curve": "BLS12-377", "arity": arity, "public_plan": plan,
                    "fixture_sha256": report["fixture_sha256"], "template_id": report["template"]["template_id"],
                    "vk_sha256": report["template"]["vk_sha256"], "lock_sha256": report["template"]["lock_sha256"],
                    "public_vectors": [row["public"] for row in report["statements"]], "witness_sha256": witnesses,
                    "wasm_sha256": report["bundle"]["module"]["sha256"],
                    "wasm_checks": {name: row["status"] for name, row in report["wasm"].items()},
                }
                print(f"Captured {suite}", flush=True)

        suite = "377-replacement-context"
        corpus.suites[suite] = {"curve": "BLS12-377", "checks": "actual witnesses across arity and Script eras"}
        for arity, wrong in ((1, 5), (5, 1), (5, 8), (8, 5)):
            parent, draft, context, _ = corpus.first[f"377-{arity}-{PUBLIC_FUSED}"]
            unlock = corpus.first[f"377-{wrong}-{PUBLIC_FUSED}"][3]
            corpus.add(suite, f"{wrong}-input-witness-on-{arity}-input-lock", parent,
                       draft.with_script(0, unlock), context, False)
        parent, draft, context, unlock = corpus.first[f"377-5-{PUBLIC_FUSED}"]
        spend = draft.with_script(0, unlock)
        corpus.add(suite, "before-chronicle", parent, spend, {**context, "activation_height": 1000}, False,
                   rejection=DISABLED_OPCODE)
        corpus.add(suite, "pre-chronicle-prevout", parent, spend, {**context, "activation_height": 4}, False,
                   rejection=DISABLED_OPCODE)

        suite = "381-nchain-parity"
        report = replay_nchain(scripts, nchain_fixture, None, 0, compare_fourthgraph=True, capture=corpus.capture(suite))
        corpus.suites[suite] = {
            "curve": report["curve"], "arity": report["public_arity"], "script_era": report["script_era"],
            "nchain_revision": report["nchain_revision"], "fixture_sha256": report["fixture_sha256"],
            "vk_sha256": report["vk_sha256"], "forth_artifact_sha256": report["fourthgraph"]["artifact_sha256"],
            "proof_sha256": [row["proof_sha256"] for row in report["replays"]["4thgraph-projective-cofactor"]],
        }
        archive = directory / "acceptance.zip"
        corpus.write(archive)
        run_fixture(archive, suites=(), samples=0)
        archive.replace(output)
    print(output)


def chain_verdict(spend, parent, context, rejection):
    try:
        validate_at_heights(spend, (parent,), **context)
    except ValueError as error:
        recognized = str(error) == rejection if rejection is not None else is_chain_gang_script_rejection(error)
        if not recognized:
            raise
        return False, str(error)
    return True, None


def run_fixture(archive, *, suites, samples):
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"replay requires chain-gang pinned to {CONTEXT_PIN}")
    with ZipFile(archive) as data:
        manifest = json.loads(data.read("manifest.json"))
        if (manifest["schema_version"], manifest["chain_gang_commit"], manifest["mode"]) != (1, CONTEXT_PIN, "consensus"):
            raise ValueError("unsupported fixture version, engine pin, or mode")
        if set(suites) - manifest["suites"].keys():
            raise ValueError("unknown acceptance suite")
        cases = [case for case in manifest["cases"] if not suites or case["suite"] in suites]
        if not cases or len({case["id"] for case in cases}) != len(cases):
            raise ValueError("missing or duplicate acceptance cases")
        transactions = {}

        def read_tx(txid):
            if txid not in transactions:
                tx = Transaction.parse(data.read(f"transactions/{txid}.bin"))
                if tx.txid() != txid:
                    raise ValueError(f"transaction bytes do not match {txid}")
                transactions[txid] = tx
            return transactions[txid]

        results, counts = [], {}
        for case in cases:
            parent, spend = read_tx(case["parent_txid"]), read_tx(case["spend_txid"])
            if len(spend.inputs) != 1 or spend.inputs[0].txid != parent.txid_wire() or spend.inputs[0].vout >= len(parent.outputs):
                raise ValueError(f"{case['id']}: unexpected prevout")
            try:
                (valid, reason), elapsed = timed(lambda: chain_verdict(spend, parent, case["context"],
                                                                       case["rejection"]), samples)
            except ValueError as error:
                raise ValueError(f"{case['id']}: unexpected validation error: {error}") from error
            if valid != case["expected"]:
                raise ValueError(f"{case['id']}: expected {case['expected']}, observed {valid}: {reason}")
            status = "accepted" if valid else "rejected"
            per_suite = counts.setdefault(case["suite"], {"accepted": 0, "rejected": 0})
            per_suite[status] += 1
            results.append({"id": case["id"], "spend_txid": case["spend_txid"], "observed": status,
                            "reason": reason, "median_ms": elapsed})
    return {"archive_sha256": sha256(archive.read_bytes()).hexdigest(), "chain_gang": engine,
            "samples": samples, "suites": counts, "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="rebuild the archive from independent proof inputs")
    build.add_argument("--edge-fixture", type=Path, required=True)
    build.add_argument("--nchain-scripts", type=Path, required=True)
    build.add_argument("--nchain-fixture", type=Path, required=True)
    build.add_argument("--output", type=Path, required=True)
    run = commands.add_parser("run", help="replay the recorded raw transactions offline")
    run.add_argument("--fixture", type=Path, default=ARCHIVE)
    run.add_argument("--suite", action="append", default=[])
    run.add_argument("--samples", type=int, default=0, help="optional median timing samples per case")
    run.add_argument("--output", type=Path, help="write detailed results as JSON")
    args = parser.parse_args()
    if args.command == "build":
        build_fixture(args.output, args.edge_fixture, args.nchain_scripts, args.nchain_fixture)
        return
    if args.samples < 0:
        run.error("--samples must be nonnegative")
    result = run_fixture(args.fixture, suites=args.suite, samples=args.samples)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(encode_json(result))
    print(f"{len(result['cases'])} chain-gang cases matched their expected outcomes")
    for suite, counts in result["suites"].items():
        print(f"{suite}: {counts['accepted']} accepted, {counts['rejected']} rejected")


if __name__ == "__main__":
    main()
