"""Compile the direct fixed-gate experiment using the checked-in Forth."""
from hashlib import sha256
import json
from pathlib import Path
import sys

CONTRACT = Path(__file__).resolve().parent
PROJECT = CONTRACT.parent
sys.path.insert(0, str(PROJECT / "reference"))
from namespace_project.direct_fixed_delivery import _lease_output, free_output
from namespace_project.direct_fixed_source import FREE_STATE, SETTLEMENT_SEQUENCE, compile_profile, load_deploy


def build():
    profile = json.loads((CONTRACT / "cases.json").read_bytes())
    spec = json.loads((CONTRACT / "project.json").read_bytes())
    payees = [bytes.fromhex(x) for x in profile["prefix_payees"]]
    if "deploy_version" in profile:
        profile = load_deploy(CONTRACT / "cases.json")
    policy = compile_profile(profile)
    script = b"\x4c\x89" + bytes(137) + b"\xab" + policy.auction_code
    free_script = free_output(policy).script
    lease_template = _lease_output(policy, bytes(84)).script
    pair_path = {"mode": 65, "signatures": 0, "script_code_offset": 140}
    return script, {
        "template_parameters": spec["parameters"],
        "source_files": {str(path.relative_to(PROJECT / "forth")): sha256(path.read_bytes()).hexdigest()
                         for path in sorted((PROJECT / "forth").rglob("*.fth"))},
        "settlement_policy": {
            "paths": {"bid": pair_path, "settle": pair_path},
            "open": {
                "mode": 65, "signatures": 0,
                "script_code_offset": len(free_script) - len(policy.auction_code),
                "script_pubkey_sha256": sha256(free_script).hexdigest(),
            },
            **({"free_five": True} if profile.get("deploy_version") == 2 else {}),
            **({"variable_open": True} if policy.variable_open else {}),
            "open_domain": policy.domain.hex(),
            "free_state": FREE_STATE.hex(),
            "price_floor": policy.price_floor, "max_rows": policy.max_rows,
            "prefix_payees": [p.hex() for p in payees],
            "lease_template": lease_template.hex(),
            "settlement_sequence": SETTLEMENT_SEQUENCE,
        },
    }
