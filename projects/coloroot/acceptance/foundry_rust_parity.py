"""Compare two separately approved Coloroot template guests with public and archived fixtures."""
import argparse
import json
from pathlib import Path

from fourthgraph.bsv.transaction import Output, Transaction
from projects.coloroot.acceptance.foundry_v1_templates import (
    BUILD,
    CR03_CASE_SHA256,
    OUTPOINT,
    OUTPUT_SHA256,
    RECOGNIZE,
    approved_archived_case,
    check,
    check_coloroot_fields,
)
from projects.coloroot.contract.build_foundry_v1 import CR03_LOCK_SHA256, HERE
from projects.coloroot.contract.foundry_templates_v1 import TEMPLATE, load_template
from shared.token_foundry import AdapterPin


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def verify(go_pin, rust_pin):
    go_host, go = load_template(go_pin[0], AdapterPin("coloroot", *go_pin[1:]))
    rust_host, rust = load_template(rust_pin[0], AdapterPin("coloroot", *rust_pin[1:]))
    require(go.pin.profile_sha256 != rust.pin.profile_sha256
            and go.pin.artifact_sha256 != rust.pin.artifact_sha256, "expected separately approved guest packages")
    require(go_host.package["script"]["sha256"] == rust_host.package["script"]["sha256"] == CR03_LOCK_SHA256
            and rust_host.template == go_host.template, "guest template differs from the approved Forth lock")
    require(rust_host.package["parameters"] == go_host.package["parameters"], "guest holder slots differ")
    require(go.capabilities == rust.capabilities, "guest Foundry capabilities differ")
    _, archived_cases = approved_archived_case()
    archived_operations = {
        label: check(adapter, archived_cases)["operations"]
        for label, adapter in (("go", go), ("rust", rust))
    }
    inputs = json.loads((HERE / "build-inputs.json").read_bytes())
    for holder in (inputs["holder"], inputs["alternate_holder"]):
        request = {"template": TEMPLATE, "params": {"holder": holder}}
        go_result, rust_result = [adapter.dispatch(*BUILD, request) for adapter in (go, rust)]
        require(dict(go_result.original) == dict(rust_result.original), "guest constructor results differ")
        expected = rust_host.template[:105] + bytes.fromhex(holder) + rust_host.template[138:]
        require(rust_result.original == {"status": "Built", "script_pubkey": expected.hex()},
                "guest constructor changed bytes outside the approved holder slot")
        parent = Transaction(inputs=(), outputs=(Output(10_000, expected), Output(10_000, b"\x51")))
        for adapter in (go, rust):
            require(adapter.dispatch(*RECOGNIZE, {"parent": parent, "vout": 0}).original == {
                "status": "Match", "parameters": holder,
            }, "guest failed to recognize the actual template output")
            require(adapter.dispatch(*RECOGNIZE, {"parent": parent, "vout": 1}).original == {"status": "NoMatch"},
                    "guest unexpectedly recognized an unrelated output")

    fixture_parent = Transaction(inputs=(), outputs=(Output(10_000, go_host.template),))
    require(check_coloroot_fields(go, fixture_parent) == check_coloroot_fields(rust, fixture_parent),
            "guest rejected different amount or holder boundaries")
    return {
        "holders": 2,
        "lock_sha256": CR03_LOCK_SHA256,
        "spend_paths": 0,
        "go_manifest_sha256": go_host.digest,
        "rust_manifest_sha256": rust_host.digest,
        "archived_issuance": {
            "outpoint": OUTPOINT,
            "txout_sha256": OUTPUT_SHA256,
            "case_sha256": CR03_CASE_SHA256,
            "operations": archived_operations,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for guest in ("go", "rust"):
        parser.add_argument(f"--{guest}-manifest", type=Path, required=True)
        parser.add_argument(f"--{guest}-manifest-sha256", required=True)
        parser.add_argument(f"--{guest}-module-sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(verify((args.go_manifest, args.go_manifest_sha256, args.go_module_sha256),
                            (args.rust_manifest, args.rust_manifest_sha256, args.rust_module_sha256)), indent=2))


if __name__ == "__main__":
    main()
