"""Run selected stages from the offline Token Foundry fixture."""

import argparse
import json
from pathlib import Path

from foundry_interfaces import run_interface_fixture
from foundry_readiness import ReadinessMismatch, timing_report, validate_missing_receipt, validate_traces
from shared.token_foundry import CONTRACT_VERSION, UnsupportedCapability


def run_check(stage, phase, provider):
    if provider is None:
        return {"status": "adapter_not_provided"}
    try:
        adapter, request, expected = provider(stage)
        pin = {"profile_sha256": adapter.pin.profile_sha256, "artifact_sha256": adapter.pin.artifact_sha256}
        try:
            actual = adapter.dispatch(stage["operation"], phase, request)
        except UnsupportedCapability:
            return {"status": "unsupported_capability", **pin}
        if actual != expected:
            return {"status": "adapter_failed", "detail": "fixture output differs from the pinned result", **pin}
        return {"status": "passed", **pin}
    except Exception as error:
        return {"status": "infrastructure_error", "detail": f"{type(error).__name__}: {error}"}


def run_readiness_check(receive, send, provider):
    if provider is None:
        return {"status": "adapter_not_provided"}
    pin = {}
    try:
        adapter, traces = provider(receive, send)
        pin = {"profile_sha256": adapter.pin.profile_sha256, "artifact_sha256": adapter.pin.artifact_sha256}
        for capability in ((receive["operation"], "validate"), (send["operation"], "prepare")):
            if capability not in adapter.capabilities:
                raise UnsupportedCapability(f"missing readiness capability {capability}")
        if any(trace.source != "measured" for trace in traces.values()):
            raise ValueError("adapter readiness requires measured traces")
        validate_traces(traces)
        return {"status": "passed", "timings": {mode: timing_report(trace) for mode, trace in traces.items()}, **pin}
    except UnsupportedCapability:
        return {"status": "unsupported_capability", **pin}
    except ReadinessMismatch as error:
        return {"status": "adapter_failed", "detail": str(error), **pin}
    except Exception as error:
        return {"status": "infrastructure_error", "detail": f"{type(error).__name__}: {error}", **pin}


def run_receipt_bootstrap_check(receive, _send, provider):
    if provider is None:
        return {"status": "adapter_not_provided"}
    pin = {}
    try:
        adapter, trace = provider(receive)
        pin = {"profile_sha256": adapter.pin.profile_sha256, "artifact_sha256": adapter.pin.artifact_sha256}
        if (receive["operation"], "validate") not in adapter.capabilities:
            raise UnsupportedCapability("missing receive validation for receipt bootstrap")
        if trace.source != "measured":
            raise ValueError("receipt bootstrap requires a measured trace")
        preparation = validate_missing_receipt(trace)
        return {"status": "passed", "preparation_starts": len(trace.preparations), "timings": {
            "accepted_ns": trace.accepted_ns,
            "queued_ns": preparation.queued_ns,
            "started_ns": preparation.started_ns,
            "send_requested_ns": trace.send_requested_ns,
        }, **pin}
    except UnsupportedCapability:
        return {"status": "unsupported_capability", **pin}
    except ReadinessMismatch as error:
        return {"status": "adapter_failed", "detail": str(error), **pin}
    except Exception as error:
        return {"status": "infrastructure_error", "detail": f"{type(error).__name__}: {error}", **pin}


def run_fixture(fixture, providers, readiness_providers=None, receipt_bootstrap_providers=None):
    if fixture["contract_version"] != CONTRACT_VERSION:
        raise ValueError("unsupported Foundry fixture version")
    stages = {stage["id"]: stage for stage in fixture["sequence"]}
    trace_checks = {}
    for name, registered, run in (
        ("readiness_checks", readiness_providers, run_readiness_check),
        ("receipt_bootstrap_checks", receipt_bootstrap_providers, run_receipt_bootstrap_check),
    ):
        registered = registered or {}
        rows = []
        for check in fixture.get(name, ()):
            receive = stages[check["receive"]]
            send = stages[check["send"]]
            if (receive["operation"] != "receive" or send["operation"] != "transfer"
                    or send["inputs"] != [receive["receipt_for"]]):
                raise ValueError("readiness fixture must spend the exact received output")
            rows.append({**check, "adapters": {
                protocol: run(receive, send, registered.get(protocol)) for protocol in providers
            }})
        trace_checks[name] = rows

    checks = [
        {**check, "adapters": {
            protocol: run_check(stages[check["stage"]], check["phase"], provider)
            for protocol, provider in providers.items()
        }}
        for check in fixture["checks"]
    ]
    return {"contract_version": CONTRACT_VERSION, "checks": checks, **trace_checks}


def spv_provider(stage):
    from spv_foundry_fixture import split_signing_probe

    return split_signing_probe(stage)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface-parity", action="store_true")
    parser.add_argument("--charter-archive", type=Path)
    parser.add_argument("--coloroot-manifest", type=Path)
    parser.add_argument("--coloroot-manifest-sha256", help="locally approved SHA-256 of the rebuilt CR03 manifest")
    parser.add_argument("--coloroot-case", type=Path)
    parser.add_argument("--coloroot-case-sha256", help="independently approved SHA-256 of the exact CR03 case file")
    args = parser.parse_args(argv)
    if not args.interface_parity and any(value is not None for value in (
            args.charter_archive, args.coloroot_manifest, args.coloroot_manifest_sha256,
            args.coloroot_case, args.coloroot_case_sha256)):
        parser.error("protocol template options require --interface-parity")
    try:
        fixture = json.loads(Path(__file__).with_name("token_foundry_lifecycle.json").read_text(encoding="utf-8"))
        if args.interface_parity:
            archive = args.charter_archive or (
                Path(__file__).resolve().parents[3] / "projects/spv-token/fixtures/two-slot-lifecycle-regtest"
            )
            report = run_interface_fixture(
                fixture, spv_provider, charter_archive=archive, coloroot_manifest=args.coloroot_manifest,
                coloroot_manifest_sha256=args.coloroot_manifest_sha256,
                coloroot_case=args.coloroot_case, coloroot_case_sha256=args.coloroot_case_sha256)
        else:
            report = run_fixture(fixture, {"spv-token": spv_provider, "coloroot": None})
    except (KeyError, OSError, TypeError, ValueError) as error:
        report = {"status": "infrastructure_error", "detail": f"{type(error).__name__}: {error}"}
        print(json.dumps(report, indent=2, sort_keys=True))
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    if args.interface_parity:
        return int(not report["parity_passed"])
    smoke_failed = not report["checks"] or any(
        row["adapters"]["spv-token"]["status"] != "passed" for row in report["checks"]
    )
    trace_failed = any(
        result["status"] not in ("passed", "adapter_not_provided")
        for name in ("readiness_checks", "receipt_bootstrap_checks")
        for row in report[name] for result in row["adapters"].values()
    )
    return int(smoke_failed or trace_failed)


if __name__ == "__main__":
    raise SystemExit(main())
