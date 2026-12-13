"""Compile the same pinned Forth request used by the standalone 4thGraph CLI."""

from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.transaction import ANYONECANPAY, CHRONICLE, SIGHASH_TYPES
from fourthgraph.compiler.api import BuildRequest, build as compile_request

CONTRACT = Path(__file__).resolve().parent


def payment_paths(script, layout):
    boundaries = {op["offset"] + 1 for op in script_listing(script) if op["op"] == "OP_CODESEPARATOR"}
    offsets = {}
    for name in ("ordinary", "companion"):
        code = bytes.fromhex(layout[name + "_script_code"])
        offset = len(script) - len(code)
        if offset not in boundaries or script[offset:] != code:
            raise ValueError(f"compiled P-384 scriptCode differs from the approved {name} anchor")
        offsets[name] = offset

    paths = {}
    for mode in sorted(SIGHASH_TYPES):
        is_otda = bool(mode & CHRONICLE)
        base = mode & 0x1f
        name = ("otda" if is_otda else "ordinary") + "-" + ("all", "none", "single")[base - 1]
        if mode & ANYONECANPAY:
            name += "-anyonecanpay"
        path = {"mode": mode, "signatures": 1, "script_code_offset": offsets["ordinary"]}
        if is_otda:
            path["requires_chronicle"] = True
            if base == 3:
                path["companion_script_code_offset"] = offsets["companion"]
        paths[name] = path
    return paths


def build():
    spec = json.loads((CONTRACT / "project.json").read_bytes())
    layout = json.loads((CONTRACT.parent / "versions" / ("v" + spec["template_version"]) / "layout.json").read_bytes())
    document = json.loads((CONTRACT / "build-request.json").read_bytes())
    request = BuildRequest.read(document, directory=CONTRACT)
    result = compile_request(request)
    script = bytes.fromhex(result["artifact"]["script_hex"])
    if len(script) != layout["lock_bytes"] or sha256(script).hexdigest() != layout["zero_owner_sha256"]:
        raise ValueError("compiled P-384 lock differs from the pinned layout")
    owner = layout["owner_offset"]
    width = layout["owner_bytes"]
    if script[owner - 2:owner + width] != bytes([0xa9, width]) + bytes(width):
        raise ValueError("compiled P-384 lock has no HASH160 owner slot at the approved offset")
    return script, {
        "request": document,
        "compiler_version": result["compiler_version"],
        "source_sha256": result["source_sha256"],
        "libraries": result["libraries"],
        "payment_paths": payment_paths(script, layout),
        "template_parameters": [
            {"name": "owner_hash160", "offset": owner, "length": width}
        ],
    }
