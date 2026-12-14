"""Serve a deterministic, unspendable lifecycle fixture through Foundry."""

from dataclasses import asdict
from hashlib import sha256

from fourthgraph.bsv.transaction import Input, Output, Transaction
from shared.foundry_app import FoundryApplication, serve_stdio
from shared.token_foundry import (
    AcceptedOutput, Adapter, AdapterPin, Operation, Phase, PrepareReceipt, ReceiptEvidence,
)


PROFILE = "cctp-fixture"
TEMPLATE = f"{PROFILE}@1"
PIN = AdapterPin(PROFILE, "11" * 32, "22" * 32)
SCRIPT = b"\x6a"
APPROVALS = {"fixture_ref": "local:cctp-approval"}
EVIDENCE = {"fixture_ref": "local:cctp-output"}
ISSUE = Transaction((Input(bytes.fromhex("33" * 32), 0),), (Output(100, SCRIPT),))
BURN = Transaction((Input(ISSUE.txid_wire(), 0),), (Output(60, SCRIPT),))


def accepted(transaction):
    return AcceptedOutput(
        f"{transaction.txid()}:0",
        sha256(transaction.outputs[0].serialize()).hexdigest(),
        PIN.profile_sha256,
    )


ISSUED = accepted(ISSUE)
CHANGE = accepted(BURN)
SECOND = Transaction((Input(BURN.txid_wire(), 0),), (Output(20, SCRIPT),))
REMAINDER = accepted(SECOND)
ISSUE_INTENT = {"units": "100", "recipient": "local:holder"}
BURN_INTENT = {"inputs": [asdict(ISSUED)], "units": "40"}
OUTPUTS = {output.outpoint: (output, units) for output, units in ((ISSUED, 100), (CHANGE, 60), (REMAINDER, 20))}


def prepare(request, intent, transaction):
    if request != intent:
        raise ValueError("expected the fixture intent")
    raw = transaction.serialize()
    return {"candidate": raw, "approval_ref": APPROVALS["fixture_ref"]}


def assemble(request, transaction, output, *, minted, burned, consumed):
    raw = transaction.serialize()
    if request != {"candidate": raw, "approvals": APPROVALS}:
        raise ValueError("expected the fixture candidate and approval reference")
    return {
        "candidate_sha256": sha256(raw).hexdigest(),
        "transaction": raw,
        "effects": {
            "minted_units": minted,
            "burned_units": burned,
            "consumed_outpoints": consumed,
            "outputs": [{**asdict(output), "units": str(transaction.outputs[0].value)}],
        },
        "minted_units": minted,
        "burned_units": burned,
        "consumed_outpoints": consumed,
        "output": asdict(output),
    }


def receipt(request):
    output = request["output"]
    recorded = OUTPUTS.get(output.outpoint)
    if recorded is None or output != recorded[0] or request["evidence"] != EVIDENCE:
        raise ValueError("expected an exact fixture output and evidence reference")
    return ReceiptEvidence(output.outpoint, output_sha256=output.output_sha256, units=recorded[1])


def plan(output):
    if output not in (CHANGE, REMAINDER):
        raise ValueError("expected the fixture change output")
    return PrepareReceipt(output, (f"local:{output.outpoint}",))


def recognize(request):
    parent, vout = request["parent"], request["vout"]
    if vout != 0 or parent not in (ISSUE, BURN, SECOND):
        return {"status": "NoMatch"}
    output = accepted(parent)
    return {"status": "Match", "outpoint": output.outpoint}


def build_lock(request):
    if request != {"template": TEMPLATE, "params": {}}:
        raise ValueError("expected the fixture template without parameters")
    return {"status": "Built", "script_pubkey": SCRIPT.hex()}


def create_host(*, second=False):
    parent, tx, output = (CHANGE, SECOND, REMAINDER) if second else (ISSUED, BURN, CHANGE)
    intent = {"inputs": [asdict(parent)], "units": "40"} if second else BURN_INTENT
    handlers = {
        (Operation.ISSUE, Phase.PREPARE): lambda request: prepare(request, ISSUE_INTENT, ISSUE),
        (Operation.ISSUE, Phase.ASSEMBLE): lambda request: assemble(
            request, ISSUE, ISSUED, minted="100", burned="0", consumed=[],
        ),
        (Operation.BURN, Phase.PREPARE): lambda request: prepare(request, intent, tx),
        (Operation.BURN, Phase.ASSEMBLE): lambda request: assemble(
            request, tx, output, minted="0", burned="40", consumed=[parent.outpoint],
        ),
        (Operation.RECEIVE, Phase.VALIDATE): receipt,
        (Operation.VERIFY, Phase.VALIDATE): receipt,
        (Operation.RECOGNIZE, Phase.VALIDATE): recognize,
        (Operation.BUILD_LOCK, Phase.PREPARE): build_lock,
    }
    return FoundryApplication({PROFILE: Adapter(PIN, PIN, handlers, receipt_planner=plan)})


if __name__ == "__main__":
    serve_stdio(create_host())
