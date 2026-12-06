"""Run selected stages from the offline Token Foundry fixture."""

import json
from pathlib import Path

from foundry_readiness import ReadinessMismatch, timing_report, validate_traces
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


def run_fixture(fixture, providers, readiness_providers=None):
    if fixture["contract_version"] != CONTRACT_VERSION:
        raise ValueError("unsupported Foundry fixture version")
    stages = {stage["id"]: stage for stage in fixture["sequence"]}
    readiness_providers = readiness_providers or {}
    readiness_checks = []
    for check in fixture.get("readiness_checks", ()):
        receive = stages[check["receive"]]
        send = stages[check["send"]]
        if (receive["operation"] != "receive" or send["operation"] != "transfer"
                or send["inputs"] != [receive["receipt_for"]]):
            raise ValueError("readiness fixture must spend the exact received output")
        readiness_checks.append({**check, "adapters": {
            protocol: run_readiness_check(receive, send, readiness_providers.get(protocol))
            for protocol in providers
        }})

    checks = [
        {**check, "adapters": {
            protocol: run_check(stages[check["stage"]], check["phase"], provider)
            for protocol, provider in providers.items()
        }}
        for check in fixture["checks"]
    ]
    return {"contract_version": CONTRACT_VERSION, "checks": checks, "readiness_checks": readiness_checks}


def spv_provider(stage):
    from spv_foundry_fixture import split_signing_probe

    return split_signing_probe(stage)


def main():
    try:
        fixture = json.loads(Path(__file__).with_name("token_foundry_lifecycle.json").read_text(encoding="utf-8"))
        report = run_fixture(fixture, {"spv-token": spv_provider, "coloroot": None})
    except (KeyError, OSError, TypeError, ValueError) as error:
        report = {"status": "infrastructure_error", "detail": f"{type(error).__name__}: {error}"}
        print(json.dumps(report, indent=2, sort_keys=True))
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    smoke_failed = not report["checks"] or any(
        row["adapters"]["spv-token"]["status"] != "passed" for row in report["checks"]
    )
    readiness_failed = any(
        result["status"] not in ("passed", "adapter_not_provided")
        for row in report["readiness_checks"] for result in row["adapters"].values()
    )
    return int(smoke_failed or readiness_failed)


if __name__ == "__main__":
    raise SystemExit(main())
