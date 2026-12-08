"""Compile the same pair covenant used by the rooted node fixture."""

from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.compiler.script.builder import ScriptBuilder


CONTRACT = Path(__file__).resolve().parent


def build():
    config = json.loads((CONTRACT / "cases.json").read_bytes())
    project = json.loads((CONTRACT / "project.json").read_bytes())
    delivery = CONTRACT / "lease-template.script"
    if project.get("persistent_lease"):
        config["credential_amount"] = project["credential_amount"]
    bindings = {
        "close-height": config["close_height"].to_bytes(4, "little"),
        "expiry-height": config["expiry_height"].to_bytes(4, "little"),
        "lease-amount": config["lease_amount"].to_bytes(8, "little"),
        "payout-hash": bytes.fromhex(config["payout_hash"]),
        "credential-amount": config["credential_amount"].to_bytes(8, "little"),
    }
    source, entry = CONTRACT / "paired.fth", "paired"
    profile_dependencies = {}
    if project.get("persistent_lease"):
        template = delivery.read_bytes()
        if not template.startswith(b"\x4c\x58" + bytes(88) + b"\xab") or len(template) <= 91:
            raise ValueError("expected the independently compiled Lease template")
        lease_code = template[91:]
        config["lease_code"] = lease_code.hex()
        bindings["lease-code-hash"] = sha256(lease_code).digest()
        profile_dependencies["lease_template_sha256"] = sha256(template).hexdigest()
        profile_dependencies["paired_source_sha256"] = sha256(source.read_bytes()).hexdigest()
        source, entry = CONTRACT / "paired-lease.fth", "paired-lease"
    code = ScriptBuilder.from_file(source, bindings=bindings).emit(entry, b"")
    prefix = b"\x4c\x5d" + bytes(93) + b"\xab"
    parameters = project["parameters"]
    return prefix + code, {
        "template_parameters": parameters,
        "source_sha256": sha256(source.read_bytes()).hexdigest(),
        "settlement_source_sha256": sha256((CONTRACT / "settlement.fth").read_bytes()).hexdigest(),
        **profile_dependencies,
        "settlement_policy": {
            "paths": {path: {"mode": 65, "signatures": 0, "script_code_offset": len(prefix)}
                      for path in ("bid", "settle")},
            **config,
        },
    }
