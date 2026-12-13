"""Compile the Lease fixture covenant with the policy shared by its ABI."""

from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.transaction import MAX_MONEY
from fourthgraph.compiler.script.builder import ScriptBuilder


CONTRACT = Path(__file__).resolve().parent
MAX_HEIGHT = 500_000_000


def build():
    config = json.loads((CONTRACT / "cases.json").read_bytes())
    bond, price, period = (config[key] for key in ("lease_amount", "renewal_price", "renewal_period"))
    recipient = bytes.fromhex(config["renewal_recipient"])
    if (
        not all(type(value) is int and 0 < value <= MAX_MONEY for value in (bond, price))
        or bond + price > MAX_MONEY
        or type(period) is not int or not 0 < period < MAX_HEIGHT
        or len(recipient) != 20
    ):
        raise ValueError("invalid fixture Lease amounts, renewal term or payout hash")
    bindings = {
        "lease-amount": bond.to_bytes(8, "little"),
        "renewal-price": price.to_bytes(8, "little"),
        "renewal-period": period.to_bytes(4, "little"),
        "renewal-recipient": recipient,
    }
    source = CONTRACT / "lease.fth"
    code = ScriptBuilder.from_file(source, bindings=bindings).emit("lease", b"")
    prefix = b"\x4c\x58" + bytes(88) + b"\xab"
    return prefix + code, {
        "source_sha256": sha256(source.read_bytes()).hexdigest(),
        "template_parameters": json.loads((CONTRACT / "project.json").read_bytes())["parameters"],
        "settlement_policy": {
            "paths": {
                path: {"mode": 0x41, "signatures": 1, "script_code_offset": len(prefix)}
                for path in ("update", "transfer", "renew")
            },
            **config,
        },
    }
