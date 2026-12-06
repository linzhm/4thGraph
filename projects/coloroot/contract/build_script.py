"""Bind Coloroot's Forth template to the approved v0.1.4 CR03 issuance fixture."""

from hashlib import sha256
import json
import lzma
from pathlib import Path
import sys

from fourthgraph import PROJECT_VERSION
from fourthgraph.bsv.transaction import Transaction


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from projects.coloroot.acceptance.run import ARCHIVE, PROFILE, load_policy
from projects.coloroot.protocol.token import FORTH, script_code, token_output


SOURCES = ("settlement-batch.fth", "settlement-common.fth", "settlement-entry.fth", "token-constructor.fth")


def issued_fixture():
    case = json.loads(Path(__file__).with_name("cases.json").read_bytes())
    txid, vout = case["outpoint"].split(":")
    with lzma.open(ARCHIVE / "transactions.json.xz", "rt", encoding="utf-8") as source:
        parent = Transaction.parse(bytes.fromhex(json.load(source)[txid]))
    if parent.txid() != txid:
        raise ValueError("issuance fixture differs from the selected outpoint")
    rows = json.loads((ARCHIVE / "lineage-evidence.json").read_bytes())["steps"]
    recipients = {row["case"]: row["recipient"] for row in rows}
    issued = recipients["issuance-0"]
    if issued["outpoint"] != case["outpoint"]:
        raise ValueError("archived issuance evidence differs from the selected outpoint")
    holder = bytes.fromhex(issued["owner_key"])
    other = bytes.fromhex(recipients["payment-0"]["owner_key"])
    return parent, int(vout), issued["colored_sats"], holder, other


def build():
    policy = load_policy(PROFILE)
    parent, vout, value, holder, other = issued_fixture()
    output = token_output(policy, holder, value)
    if parent.outputs[vout] != output:
        raise ValueError("Forth output differs from the approved issuance output")
    lock = output.script
    alternate = token_output(policy, other, value).script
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
        "settlement_profile_sha256": sha256(PROFILE.read_bytes()).hexdigest(),
        "script_code_sha256": sha256(code).hexdigest(),
        "script_code_offset": len(lock) - len(code),
    }
