"""Compile the Path and its fixture Free policy from project Forth sources."""
from hashlib import sha256
import json
from pathlib import Path
import sys

CONTRACT = Path(__file__).resolve().parent
PROJECT = CONTRACT.parent
sys.path.insert(0, str(PROJECT / "reference"))
from namespace_project.path import PathState, compile_path, tx
from namespace_project.root import compile_root


def build():
    cfg = json.loads((CONTRACT / "cases.json").read_bytes())
    five = cfg.get("deploy_version") in (4, 9)
    if five:
        from namespace_project.direct_fixed_delivery import free_output
        from namespace_project.direct_fixed_source import compile_profile, validate_deploy
        validate_deploy(cfg)
        free = free_output(compile_profile(cfg))
        path = compile_path(free, five=True)
    else:
        root = compile_root(chain_id=bytes.fromhex(cfg["chain_id"]), payout_hash=bytes.fromhex(cfg["payout_hash"]))
        free = tx.Output(root.pair.credential_amount, root.free_lock)
        path = compile_path(free, path_amount=cfg["path_amount"])
    template = path.path(PathState()).script
    return template, {
        "template_parameters": [],
        "source_files": {str(p.relative_to(PROJECT / "forth")): sha256(p.read_bytes()).hexdigest()
                         for p in sorted((PROJECT / "forth").rglob("*.fth"))},
        "settlement_policy": {
            "paths": {"expand": {"mode": 65, "signatures": 0, "script_code_offset": 39}},
            "path_amount": path.path_amount,
            **({"five": True} if five else {}),
            "free_amount": free.value,
            "free_script": free.script.hex(),
        },
    }
