"""Offline Charter native preparations from fixed archive parents. Never submit."""

import argparse
from dataclasses import asdict
from functools import lru_cache

from hashlib import sha256
import json
import lzma
from pathlib import Path

from burn_receipt import BurnReceipt
from charter_two_slot_case import ARCHIVE_SHA256, SUMMARY_SHA256, TWO_SLOT_PIN, approved_bytes
from lifecycle import POLICY_SCHEMA, Prepared
import prepared_lifecycle_wire as codec
from prepared_lifecycle_wire import ACTIVE, read_state
from shared.foundry_app import APP_VERSION, FoundryApplication
from shared.token_foundry import Adapter, Operation, Phase, ReceiptEvidence
from shared.transaction import Transaction

ROOT = Path(__file__).resolve().parents[1] / "fixtures/two-slot-lifecycle-regtest"
KEY_FILE = "416a8b9b3f490ee921d79f00fe24d6b7dc3f10ad251e56acc3a0029d8db094a3"
POLICY = bytes.fromhex(TWO_SLOT_PIN.profile_sha256)


def ref(tx, i):
    return dict(outpoint=f"{tx.txid()}:{i}", profile_sha256=POLICY.hex(),
                output_sha256=sha256(tx.outputs[i].serialize()).hexdigest())


def load():
    approved_bytes(Path(codec.__file__), TWO_SLOT_PIN.artifact_sha256, "wire codec")
    report = json.loads(approved_bytes(ROOT / "summary.json", SUMMARY_SHA256, "summary"))
    key = json.loads(approved_bytes(ROOT / "mint-300-proof.json", KEY_FILE, "key"))
    config = dict(report, schema=POLICY_SCHEMA, network="regtest", verification_key=key, layout="prefix")
    archive = approved_bytes(ROOT / "packets.json.xz", ARCHIVE_SHA256, "parents")
    actions = json.loads(lzma.decompress(archive))["actions"]
    parents = {}
    for row in actions.values():
        for packet in row["parents"]:
            tx = Transaction.parse(bytes.fromhex(packet["raw"]))
            parents[tx.txid_wire()] = tx

    def inputs(name):
        archived = Transaction.parse(bytes.fromhex(actions[name]["payment"]["raw"]))
        items = []
        for vin in archived.inputs[2:]:
            parent = parents[vin.txid]
            item = dict(transaction=parent.serialize().hex(), vout=vin.vout)
            if name != "mint-300":
                item["companion"] = parents[parent.inputs[0].txid].serialize().hex()
            items.append(item)
        return dict(inputs=items, companion=parents[archived.inputs[0].txid].serialize().hex(),
                    verifier=parents[archived.inputs[1].txid].serialize().hex())

    history = {name: Transaction.parse(bytes.fromhex(item["payment"]["raw"]))
               for name, item in actions.items()}
    return config, inputs("mint-300"), inputs("partial-burn"), inputs("full-burn"), history


def unsigned(tx):
    for i in range(len(tx.inputs)):
        tx = tx.with_script(i, b"")
    return tx.serialize().hex()


def archive_validator(history):
    @lru_cache(maxsize=1)
    def checked():
        from lifecycle_archive import replay_results

        verified = {}
        for name, payment in replay_results(ROOT):
            tx = payment.transaction
            if tx.serialize() != history[name].serialize() or len(tx.inputs) != 4:
                raise ValueError("different replay transaction")
            verified[name] = tx
        if set(verified) != set(history):
            raise ValueError("incomplete archive replay")
        return verified

    def validate(request):
        output = request["output"]
        evidence = request["evidence"]
        name = evidence.get("archive")
        if name not in ("mint-300", "partial-burn"):
            raise ValueError("unsupported archived receipt")
        tx = history[name]
        if evidence != dict(archive=name, transaction=tx.serialize().hex(), candidate=unsigned(tx)):
            raise ValueError("different signed archive or candidate")
        slots = (1,) if name == "mint-300" else (0, 1)
        slot = next((i for i in slots if ref(tx, i) == asdict(output)), None)
        if slot is None:
            raise ValueError("wrong archived output")
        state = read_state(checked()[name].outputs[slot], POLICY)
        if state.kind != ACTIVE:
            raise ValueError("expected active token")
        return ReceiptEvidence(output.outpoint, provenance="script-replay",
                               output_sha256=output.output_sha256, units=state.units)

    return validate


def preview(*, verify=False):
    config, mint, spend, follow, history = load()
    change = history["partial-burn"]
    next_refs = [ref(change, i) for i in (0, 1)]
    if any(x["transaction"] != change.serialize().hex() or x["vout"] != i
           for i, x in enumerate(follow["inputs"])):
        raise ValueError("unexpected continuation parents")
    coins = [(Transaction.parse(bytes.fromhex(x["transaction"])), x["vout"]) for x in spend["inputs"]]
    refs = [ref(tx, i) for tx, i in coins]
    states = [read_state(tx.outputs[i], POLICY) for tx, i in coins]

    def prepare(name, request):
        native = Prepared.build(config, name, request)
        if native.policy.digest != POLICY:
            raise ValueError("unexpected native policy")
        return dict(candidate=native.transaction.serialize(), signing=native.signer_request(),
                    proving=native.proving_request())

    def issue(intent):
        if intent.get("context") == {"archive": "mint-300"} and set(intent) == {"recipient", "units", "context"}:
            event = history["mint-300"].outputs[3].script[-32:]
            return prepare("issue", dict(mint, owner=intent["recipient"], units=int(intent["units"]),
                                         deposit_event=event.hex()))
        if set(intent) != {"recipient", "units"}:
            raise ValueError("fixed archive issue context")
        return prepare("issue", dict(mint, owner=intent["recipient"], units=int(intent["units"]),
                                     deposit_event=sha256(b"offline-preview-only").hexdigest()))

    def burn(intent):
        if intent == dict(inputs=next_refs, units="125"):
            return prepare("burn", dict(follow, outputs=[None, None],
                                        burn=dict(units=125, recipient=config["evm"]["recipient"])))
        if set(intent) != {"inputs", "units"} or intent["inputs"] != refs:
            raise ValueError("expected both exact archived inputs in order")
        amount = int(intent["units"])
        outputs = [dict(owner=s.owner.hex(), units=s.units - (amount if i == 0 else 0))
                   for i, s in enumerate(states)]
        return prepare("burn", dict(spend, outputs=outputs,
                                    burn=dict(units=amount, recipient=config["evm"]["recipient"])))

    def recognize(request):
        tx = Transaction.parse(request["parent"].serialize())
        i = request["vout"]
        try:
            state = read_state(tx.outputs[i], POLICY)
        except ValueError:
            return dict(status="NoMatch")
        if state.kind != ACTIVE:
            return dict(status="NoMatch")
        return dict(status="Match", units=str(state.units), owner=state.owner.hex(), output=ref(tx, i))

    handlers = {
        (Operation.ISSUE, Phase.PREPARE): issue,
        (Operation.BURN, Phase.PREPARE): burn,
        (Operation.RECOGNIZE, Phase.VALIDATE): recognize,
    }
    if verify:
        validate = archive_validator(history)
        for operation in (Operation.RECEIVE, Operation.VERIFY):
            handlers[operation, Phase.VALIDATE] = validate
    adapter = Adapter(TWO_SLOT_PIN, TWO_SLOT_PIN, handlers)
    return FoundryApplication({"archive": adapter}), refs, states, history, config["asset"]["issuance_outpoint"]


def call(host, method, **payload):
    response = host.call(dict(version=APP_VERSION, profile="archive", method=method, input=payload))
    if not response["ok"]:
        raise ValueError(response["error"])
    return response["result"]


def trace(history, anchor):
    edges = {
        "mint-300": (), "mint-200": (("mint-300", 0),), "mint-150": (("mint-200", 0),),
        "alice-to-bob": (("mint-300", 1), ("mint-200", 1)),
        "bob-to-carol": (("alice-to-bob", 0), ("mint-150", 1)),
        "freeze-carol": (("bob-to-carol", 0), ("bob-to-carol", 1)),
        "unfreeze-carol": (("freeze-carol", 0), ("freeze-carol", 1)),
        "partial-burn": (("unfreeze-carol", 0), ("unfreeze-carol", 1)),
        "full-burn": (("partial-burn", 0), ("partial-burn", 1)),
    }
    if history["mint-300"].inputs[2].outpoint().hex() != anchor:
        raise ValueError("wrong issuance anchor")
    for name, links in edges.items():
        for vin, (parent, slot) in enumerate(links, 2):
            item = history[name].inputs[vin]
            if (item.txid, item.vout) != (history[parent].txid_wire(), slot):
                raise ValueError("archived business input mismatch")
    return {name: history[name].txid() for name in edges}


def receipts(host, name, tx, plan, slots):
    evidence = dict(archive=name, transaction=tx.serialize().hex(), candidate=plan["candidate"])
    rows = []
    for i, units in slots:
        args = dict(output=ref(tx, i), evidence=evidence, expected_units=str(units))
        received = call(host, "validate", operation="receive", **args)
        verified = call(host, "validate", operation="verify", **args)
        if received != verified or verified["provenance"] != "script-replay":
            raise ValueError("inconsistent archive receipt")
        rows.append(verified)
    return rows


def continuation(host, history, refs, *, verify=False):
    effects = {}
    matches = []
    for name, amount in (("partial-burn", "300"), ("full-burn", "125")):
        archived = history[name]
        plan = call(host, "prepare", operation="burn", intent=dict(inputs=refs, units=amount))
        draft = Transaction.parse(bytes.fromhex(plan["candidate"]))
        if (draft.outputs != archived.outputs or
                [i.outpoint() for i in draft.inputs] != [i.outpoint() for i in archived.inputs]):
            raise ValueError("different burn inputs or outputs")
        if verify:
            if unsigned(archived) != plan["candidate"]:
                raise ValueError("different burn candidate")
            burn = BurnReceipt.parse(archived.outputs[2])
            effects[name] = dict(network="regtest", profile=POLICY.hex(),
                                 asset=burn.asset_id.hex(), reserve_domain=burn.reserve_domain,
                                 burn_txid=archived.txid(), burn_vout=2,
                                 recipient=burn.recipient.hex(), fee=str(burn.fee),
                                 consumed_outpoints=[f"{i.txid[::-1].hex()}:{i.vout}"
                                                     for i in archived.inputs[2:]],
                                 burned_units=str(burn.quantity))
        if name == "partial-burn":
            if verify:
                effects[name]["receipts"] = receipts(host, name, archived, plan, [(0, 50), (1, 75)])
            matches = [call(host, "recognize", transaction=archived.serialize().hex(),
                            vout=i)["original"] for i in (0, 1)]
            if [m.get("units") for m in matches] != ["50", "75"]:
                raise ValueError("unexpected archived change")
            refs = [m["output"] for m in matches]
    return dict(verified_effects=effects, archived_change=matches,
                next_candidate_sha256=plan["candidate_sha256"],
                next_operation="full burn 125", matched_archived_inputs_and_outputs=True)


def verify_archive(host, history):
    mint = history["mint-300"]
    owner = read_state(mint.outputs[1], POLICY).owner.hex()
    plan = call(host, "prepare", operation="issue",
                intent=dict(recipient=owner, units="300", context={"archive": "mint-300"}))
    draft = Transaction.parse(bytes.fromhex(plan["candidate"]))
    if (draft.outputs != mint.outputs or
            [i.outpoint() for i in draft.inputs] != [i.outpoint() for i in mint.inputs]):
        raise ValueError("different issuance inputs or outputs")
    return receipts(host, "mint-300", mint, plan, [(1, 300)])


def run(*, verify=False):
    host, refs, states, history, anchor = preview(verify=verify)
    result = {"scope": "independent unsigned previews, provisional outpoints only"}
    for op, intent, indices in (
        ("issue", dict(recipient=states[0].owner.hex(), units="100"), [1]),
        ("burn", dict(inputs=refs, units="40"), [0, 1]),
    ):
        plan = call(host, "prepare", operation=op, intent=intent)
        raw = plan["candidate"]
        outputs = [call(host, "recognize", transaction=raw, vout=i)["original"] for i in indices]
        result[op] = dict(candidate_sha256=plan["candidate_sha256"], outputs=outputs)
    result["archived_links"] = trace(history, anchor)
    result["continuation"] = continuation(host, history, refs, verify=verify)
    if verify:
        result["mint_receipts"] = verify_archive(host, history)
        result["historical_script_checks"] = {
            name: dict(txid=tx.txid(), inputs=len(tx.inputs)) for name, tx in history.items()
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-archive", action="store_true",
                        help="run signed archive replay using the pinned chain-gang environment")
    parser.add_argument("--pending-db", help="record verified events for finality review only")
    parser.add_argument("--request-ref")
    args = parser.parse_args()
    if args.pending_db or args.request_ref:
        if not (args.verify_archive and args.pending_db and args.request_ref):
            parser.error("pending intake requires --verify-archive, --pending-db and --request-ref")
        from sdk.interop.cctp_pending import record
        print(json.dumps(record(args.pending_db, args.request_ref, run(verify=True)), indent=2))
    else:
        print(json.dumps(run(verify=args.verify_archive), indent=2))
