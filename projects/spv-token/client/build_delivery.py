"""Build a versioned standalone SPV Token delivery from isolated-node evidence."""

import argparse
from hashlib import sha256
from io import BytesIO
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


def validate_approval(approval, deployment_sha256, verifier_sha256):
    if (approval["schema"] != "spv-token.demo70-recursive-approval/1"
            or approval["deployment_sha256"] != deployment_sha256 or approval["verifier_sha256"] != verifier_sha256):
        raise ValueError("the recursive demo must use its approved verifier and deployment")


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


def recursive_files(directory, profile_sha256):
    summary = read(directory / "summary.json")
    policy = read(directory / "policy.json")
    approval = read(directory / "approval.json")
    verifier = (directory / "payment-binding").read_bytes()
    deployment_sha256 = sha256(json.dumps(policy, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    validate_approval(approval, deployment_sha256, sha256(verifier).hexdigest())
    if policy["profile_sha256"] != profile_sha256:
        raise ValueError("recursive management receipts must use the managed delivery policy")
    for stage in ("freeze", "unfreeze"):
        receipt = summary[stage]["restored"]
        if (receipt["proof"] != "verified" or receipt["inclusion"] != "verified" or receipt["units"] != 18
                or receipt["frozen"] != (stage == "freeze") or receipt["ancestor_transactions_replayed"] != 0):
            raise ValueError("delivery requires both verified cold-wallet management receipts")
    if (summary["consumed_prepare"] != "rejected" or summary["freeze"]["prepare"] != "rejected"
            or summary["onward"]["verifier_funding"]["current_spend"] != "unspent"):
        raise ValueError("delivery requires the mined cold-wallet preparation run")
    names = ["policy.json", "approval.json", "summary.json", "active-parent.wire", "onward-intent.json"]
    for stage in ("freeze", "unfreeze"):
        names.extend(f"{stage}-{part}.json" for part in ("expect", "checkpoint", "inclusion"))
        names.append(f"{stage}.receipt")
    return verifier, {name: (directory / name).read_bytes() for name in names}


def dual_lineage_files(directory, profile_sha256):
    policy = read(directory / "policy.json")
    verifier = (directory / "payment-binding").read_bytes()
    merge = read(directory / "merge-approval.json")
    burn = read(directory / "burn-approval.json")
    deployment_sha256 = sha256(json.dumps(policy, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    for approval in (merge, burn):
        validate_approval(approval, deployment_sha256, sha256(verifier).hexdigest())
    if (policy["profile_sha256"] != profile_sha256 or burn["merge_image_id"] != merge["image_id"]
            or merge["lineage_policy_sha256"] != burn["lineage_policy_sha256"]):
        raise ValueError("the merge and burn receipts must use one approved dual-issuance policy")
    names = ["policy.json", "merge-approval.json", "burn-approval.json", "merge.receipt", "burn.receipt",
             "expect.json", "proof-measurements.json", "observed-supply.json"]
    for stage in ("merge", "onward-payment", "partial-burn", "full-burn"):
        names.extend(f"{stage}/{name}.json" for name in ("checkpoint", "inclusion"))
    names.extend(("merge/wallet-expect-0.json", "merge/wallet-expect-1.json",
                  "onward-payment/wallet-expect.json", "partial-burn/wallet-expect.json"))
    return verifier, {name: (directory / name).read_bytes() for name in names}


def burn_verifier_app():
    source = PROJECT / "proofs/payment_binding"
    modules = {"__main__.py": source / "verify_burn.py", "verify_lineage.py": source / "verify_lineage.py",
               "statement.py": PROJECT / "reference/statement.py", "wallet_receipt.py": PROJECT / "reference/wallet_receipt.py",
               "shared/transaction.py": ROOT / "shared/transaction.py", "shared/script.py": ROOT / "shared/script.py"}
    stream = BytesIO()
    stream.write(b"#!/usr/bin/env python3\n")
    with ZipFile(stream, "w") as archive:
        archive.writestr(ZipInfo("shared/__init__.py"), b"")
        for name, path in sorted(modules.items()):
            archive.writestr(ZipInfo(name), path.read_bytes(), compress_type=ZIP_DEFLATED)
    return stream.getvalue()


def archived_script_probe(managed, report, node):
    native = {"issuance-anchor": "anchor-funding", "genesis-right": "issuance-rights",
              "authorized-mint": "issuer-mint", "proof-funding-1": "first-payment-funding"}
    stages = (*native, "first-payment", "freeze-carol", "unfreeze-carol", "restored-holder-transfer")
    composition = managed / "deployment.operator.json"
    if not composition.is_file() or not all(name in node["stages"] for name in stages):
        return None
    deployment = read(composition)
    rows = []
    for name in stages:
        accepted = node["stages"][name]["preflight"]
        if name in native:
            operation = deployment["operations"][native[name]]
            txid, signed = operation["txid"], operation["signed_transaction"]
            parents = [operation["intent"]["input"]["transaction"]]
        else:
            case = report["cases"][name]
            request = read(managed / case["spend_request"])
            txid, signed, parents = case["txid"], request["transaction_hex"], request["parents"]
        scripts = accepted["input_scripts"]
        if (txid != accepted["txid"] or len(signed) != 2 * accepted["transaction_bytes"] or len(scripts) != len(parents)
                or any(row["result"] != "ok" for row in scripts)):
            raise ValueError("archived Script probe differs from the measured transaction or input flags")
        rows.append({"name": name, "txid": txid, "signed_transaction": signed, "parents": parents,
                     "flags": [row["flags"] for row in scripts]})
    return {"schema": "spv-token.testnet-script-probe/1", "scope": node["scope"],
            "profile_sha256": report["profile_sha256"], "transactions": rows}


def deliver(version, dual, managed, node, output, recursive=None, dual_lineage=None):
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT):
        raise ValueError("build the delivery from a clean checkout of the recorded source revision")
    dual_report, dual_files = evidence_files(dual / "evidence")
    managed_report, managed_files = evidence_files(managed)
    node_report = read(node / "summary.json")
    renewal = node_report["wallet_local_renewal"]
    if node_report["scope"] != "isolated-regtest-node-admission" or len(renewal["hops"]) != 5:
        raise ValueError("delivery requires the isolated deployment replay with five measured renewals")
    if renewal["issued_policy_sha256"] != managed_report["profile_sha256"]:
        raise ValueError("node replay and managed delivery evidence must use the same issued policy")
    cold_wallet = recursive_files(recursive, managed_report["profile_sha256"]) if recursive is not None else None
    dual_proofs = dual_lineage_files(dual_lineage, dual_report["profile_sha256"]) if dual_lineage is not None else None
    script_probe = archived_script_probe(managed, managed_report, node_report)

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
                            "cold_wallet_portable_proof": "managed-regtest-wallet" if cold_wallet else "pending"}}
            if dual_proofs is not None:
                manifest["evidence"]["dual_portable_proof"] = "merge-and-burn-regtest"
            if script_probe is not None:
                manifest["evidence"]["testnet_script_probe"] = "archived-regtest-inputs"
            add("manifest.json", (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode())
            copy(PROJECT / "proofs", "", ("replay_demo70_delivery.py", "replay_demo70_dual_wallet.py",
                                          "replay_demo70_regtest_wallet.py"))
            copy(PROJECT / "fixtures/testnet-preflight", "testnet/", ("chronicle-checkpoint.json", "chronicle-coinbase.json"))
            if script_probe is not None:
                add("testnet/managed-script-probe.json", (json.dumps(script_probe, sort_keys=True, separators=(",", ":")) + "\n").encode())
            copy(dual, "dual/", ("summary.json", "summary.md", "wallet.json"))
            copy(dual / "evidence", "dual/evidence/", dual_files)
            copy(managed, "managed/", managed_files)
            copy(node, "node/", ("summary.json", "live-wallets.json", "onward.receipt.json", "source.receipt.json"))
            if cold_wallet is not None:
                verifier, files = cold_wallet
                add("recursive/payment-binding", verifier, mode=0o755)
                for name, data in sorted(files.items()):
                    add(f"recursive/{name}", data)
            if dual_proofs is not None:
                verifier, files = dual_proofs
                add("dual-lineage/payment-binding", verifier, mode=0o755)
                add("dual-lineage/verify-burn.pyz", burn_verifier_app(), mode=0o755)
                for name, data in sorted(files.items()):
                    add(f"dual-lineage/{name}", data)
            archive.writestr(ZipInfo("SHA256SUMS"), "".join(checksums))
        output.hardlink_to(candidate)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    for flag in ("dual-run", "managed-evidence", "node-replay", "output"):
        parser.add_argument(f"--{flag}", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--recursive-demo", type=lambda value: Path(value).resolve(), help="recursive wallet replay directory")
    parser.add_argument("--dual-lineage", type=lambda value: Path(value).resolve(), help="verified dual-issuance receipt directory")
    args = parser.parse_args()
    try:
        deliver(args.version, args.dual_run, args.managed_evidence, args.node_replay, args.output,
                args.recursive_demo, args.dual_lineage)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"delivery build failed: {error}\n")


if __name__ == "__main__":
    main()
