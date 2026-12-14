"""Compile the existing role-03 direct Lease template and owner policy."""

from hashlib import sha256
import json
from pathlib import Path
import sys

CONTRACT = Path(__file__).resolve().parent
PROJECT = CONTRACT.parent
sys.path.insert(0, str(PROJECT / "reference"))

from namespace_project.direct_fixed_delivery import MAX_RAW_BYTES, _lease_output
from namespace_project.direct_fixed_lease import MAX_CREDITS, OPERATIONS, RENEWAL_PRICE
from namespace_project.direct_fixed_source import RESERVE, compile_profile, load_deploy


def build():
    fixture = json.loads((CONTRACT / "cases.json").read_bytes())
    spec = json.loads((CONTRACT / "project.json").read_bytes())
    payees = tuple(bytes.fromhex(key) for key in fixture["prefix_payees"])
    if "deploy_version" in fixture:
        fixture = load_deploy(CONTRACT / "cases.json")
    policy = compile_profile(fixture, batch=spec["profile"] == "yns-batch-claim-v11")
    template = _lease_output(policy, bytes(84)).script
    prefix = len(template) - len(policy.lease_code)
    rule = {"mode": 65, "signatures": 1, "script_code_offset": prefix}
    return template, {
        "template_parameters": spec["parameters"],
        "source_files": {str(path.relative_to(PROJECT / "forth")): sha256(path.read_bytes()).hexdigest()
                         for path in sorted((PROJECT / "forth").rglob("*.fth"))},
        "settlement_policy": {
            "paths": {path: rule for path in OPERATIONS},
            "lease_amount": RESERVE, "renewal_price": RENEWAL_PRICE,
            "renewal_credits": policy.renewal_credits, "renewal_recipient": payees[0].hex(),
            **({"transfer_slots": b"".join(policy.prefix_payees[:5]).hex()} if policy.transfer_occupancy else {}),
            "max_credits": MAX_CREDITS, "max_raw_bytes": MAX_RAW_BYTES,
        },
    }
