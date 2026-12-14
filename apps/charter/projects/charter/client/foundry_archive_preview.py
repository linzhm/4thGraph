"""Offline Charter native preparations from fixed archive parents. Never submit."""

from hashlib import sha256
import json
import lzma
from pathlib import Path

from charter_two_slot_case import ARCHIVE_SHA256, SUMMARY_SHA256, TWO_SLOT_PIN, approved_bytes
from lifecycle import POLICY_SCHEMA, Prepared
import prepared_lifecycle_wire as codec
from prepared_lifecycle_wire import ACTIVE, read_state
from shared.foundry_app import APP_VERSION, FoundryApplication
from shared.token_foundry import Adapter, Operation, Phase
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
            if name == "partial-burn":
                item["companion"] = parents[parent.inputs[0].txid].serialize().hex()
            items.append(item)
        return dict(inputs=items, companion=parents[archived.inputs[0].txid].serialize().hex(),
                    verifier=parents[archived.inputs[1].txid].serialize().hex())

    return config, inputs("mint-300"), inputs("partial-burn")


def preview():
    config, mint, spend = load()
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
        if set(intent) != {"recipient", "units"}:
            raise ValueError("fixed archive issue context")
        return prepare("issue", dict(mint, owner=intent["recipient"], units=int(intent["units"]),
                                     deposit_event=sha256(b"offline-preview-only").hexdigest()))

    def burn(intent):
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

    adapter = Adapter(TWO_SLOT_PIN, TWO_SLOT_PIN, {
        (Operation.ISSUE, Phase.PREPARE): issue,
        (Operation.BURN, Phase.PREPARE): burn,
        (Operation.RECOGNIZE, Phase.VALIDATE): recognize,
    })
    return FoundryApplication({"archive": adapter}), refs, states


def call(host, method, **payload):
    response = host.call(dict(version=APP_VERSION, profile="archive", method=method, input=payload))
    if not response["ok"]:
        raise ValueError(response["error"])
    return response["result"]


def run():
    host, refs, states = preview()
    result = {"scope": "independent unsigned previews, provisional outpoints only"}
    for op, intent, indices in (
        ("issue", dict(recipient=states[0].owner.hex(), units="100"), [1]),
        ("burn", dict(inputs=refs, units="40"), [0, 1]),
    ):
        plan = call(host, "prepare", operation=op, intent=intent)
        raw = plan["candidate"]
        outputs = [call(host, "recognize", transaction=raw, vout=i)["original"] for i in indices]
        result[op] = dict(candidate_sha256=plan["candidate_sha256"], outputs=outputs)
    return result


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
