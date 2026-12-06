"""Build the Coloroot CR03 Forth template from approved public inputs."""

from hashlib import sha256
import json
from pathlib import Path
import sys

from fourthgraph import PROJECT_VERSION


PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT.parents[1]))
from projects.coloroot.protocol.profile import parse_policy
from projects.coloroot.protocol.token import BatchSettlementPolicy, FORTH, SUPPLY, script_code, token_output


SOURCES = ("settlement-batch.fth", "settlement-common.fth", "settlement-entry.fth", "token-constructor.fth")


def build():
    inputs = json.loads(Path(__file__).with_name("build-inputs.json").read_bytes())
    profile = (PROJECT / inputs["settlement_profile"]).resolve()
    if not profile.is_relative_to(PROJECT):
        raise ValueError("settlement profile lies outside the Coloroot project")
    profile_bytes = profile.read_bytes()
    profile_digest = sha256(profile_bytes).hexdigest()
    if profile_digest != inputs["settlement_profile_sha256"]:
        raise ValueError("settlement profile differs from the approved build digest")
    policy = parse_policy(profile_bytes)
    if not isinstance(policy, BatchSettlementPolicy):
        raise ValueError("the CR03 template requires a batched settlement profile")
    holder = bytes.fromhex(inputs["holder"])
    other = bytes.fromhex(inputs["alternate_holder"])
    lock = token_output(policy, holder, SUPPLY).script
    alternate = token_output(policy, other, SUPPLY).script
    if holder == other or lock.count(holder) != 1 or alternate.count(other) != 1:
        raise ValueError("holder slot is ambiguous in the Forth template")
    offset = lock.index(holder)
    if alternate != lock[:offset] + other + lock[offset + len(holder):]:
        raise ValueError("Forth holder bindings differ outside the fixed-width slot")
    code = script_code(batched=True)
    if not lock.endswith(code):
        raise ValueError("Forth template does not contain the approved scriptCode")
    return lock, {
        "compiler_version": PROJECT_VERSION,
        "source_sha256": {f"forth/{name}": sha256((FORTH / name).read_bytes()).hexdigest() for name in SOURCES},
        "template_parameters": [{"name": "holder", "offset": offset, "length": len(holder)}],
        "settlement_profile_sha256": profile_digest,
        "script_code_sha256": sha256(code).hexdigest(),
        "script_code_offset": len(lock) - len(code),
    }
