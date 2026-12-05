"""Build a versioned standalone SPV Token delivery from isolated-node evidence."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_cli import build


ROOT = Path(__file__).resolve().parents[3]
PROJECT = ROOT / "projects/spv-token"


def read(path):
    return json.loads(path.read_bytes())


def evidence_files(directory):
    report = read(directory / "continuing-proof-report.json")
    if report["chain_inclusion"] != "isolated-regtest-confirmed" or report["profile"]["approval"] != "test-only":
        raise ValueError("delivery requires mined regtest evidence from a test-only policy")
    prover = read(directory / "prover-manifest.json")
    if prover["profile_sha256"] != report["profile_sha256"]:
        raise ValueError("prover manifest does not match the mined policy")
    names = {"continuing-proof-report.json", "prover-manifest.json"}
    names.update(report["wallet_views"].values())
    names.update(report["operator_operations"].values())
    names.update(row["spend_request"] for row in report["cases"].values())
    for optional in ("deployment.operator.json", "merge/same-spend-lock-build.json"):
        if (directory / optional).is_file():
            names.add(optional)
    return report, names


def deliver(version, dual, managed, node, output):
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT):
        raise ValueError("commit tracked changes before packaging the recorded source revision")
    dual_report, dual_files = evidence_files(dual / "evidence")
    managed_report, managed_files = evidence_files(managed)
    node_report = read(node / "summary.json")
    renewal = node_report["wallet_local_renewal"]
    if node_report["scope"] != "isolated-regtest-node-admission" or len(renewal["hops"]) != 5:
        raise ValueError("delivery requires the isolated deployment replay with five measured renewals")
    if renewal["issued_policy_sha256"] != managed_report["profile_sha256"]:
        raise ValueError("node replay and managed delivery evidence must use the same issued policy")

    with TemporaryDirectory(prefix=".spv-token-delivery-", dir=output.parent) as scratch:
        cli = Path(scratch) / "spv-token"
        build(ROOT, cli)
        candidate = Path(scratch) / "delivery.zip"
        with ZipFile(candidate, "x", compression=ZIP_DEFLATED) as archive:
            checksums = []

            def add(name, data, mode=0o644):
                entry = ZipInfo(name)
                entry.external_attr = (0o100000 | mode) << 16
                archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
                checksums.append(f"{sha256(data).hexdigest()}  {name}\n")

            def copy(directory, prefix, names):
                for name in sorted(names):
                    path = (directory / name).resolve()
                    if not path.is_relative_to(directory) or path.suffix not in (".json", ".md", ".py"):
                        raise ValueError(f"unexpected delivery input: {name}")
                    add(prefix + path.relative_to(directory).as_posix(), path.read_bytes())

            add("spv-token", cli.read_bytes(), mode=0o755)
            add("README.md", (PROJECT / "docs/release-candidate.md").read_bytes())
            shared_requirements = (ROOT / "shared/requirements-chronicle.txt").read_text().splitlines()
            cli_requirements = (PROJECT / "client/requirements.txt").read_text().splitlines()
            pins = [*shared_requirements, *(line for line in cli_requirements if not line.startswith("-r "))]
            add("requirements.txt", ("\n".join(pins) + "\n").encode())
            manifest = {"version": version, "source_commit": revision, "profile_sha256": {
                "dual_issuance": dual_report["profile_sha256"], "managed": managed_report["profile_sha256"],
            }, "evidence": {"two_slot": "archived-regtest", "demo70": "isolated-regtest-confirmed",
                            "testnet": "preflight-and-node-adapter", "funded_public_testnet": "pending",
                            "cold_wallet_portable_proof": "pending"}}
            add("manifest.json", (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode())
            copy(PROJECT / "proofs", "", ("replay_demo70_delivery.py", "replay_demo70_dual_wallet.py",
                                          "replay_demo70_regtest_wallet.py"))
            copy(PROJECT / "fixtures/testnet-preflight", "testnet/", ("chronicle-checkpoint.json", "chronicle-coinbase.json"))
            copy(dual, "dual/", ("summary.json", "summary.md", "wallet.json"))
            copy(dual / "evidence", "dual/evidence/", dual_files)
            copy(managed, "managed/", managed_files)
            copy(node, "node/", ("summary.json", "live-wallets.json", "onward.receipt.json", "source.receipt.json"))
            archive.writestr(ZipInfo("SHA256SUMS"), "".join(checksums))
        output.hardlink_to(candidate)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    for flag in ("dual-run", "managed-evidence", "node-replay", "output"):
        parser.add_argument(f"--{flag}", type=lambda value: Path(value).resolve(), required=True)
    args = parser.parse_args()
    try:
        deliver(args.version, args.dual_run, args.managed_evidence, args.node_replay, args.output)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"delivery build failed: {error}\n")


if __name__ == "__main__":
    main()
