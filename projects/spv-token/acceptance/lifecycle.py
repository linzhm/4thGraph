"""Construct the pinned local fixture and bind its policy roles to wire transactions."""

from dataclasses import dataclass
from functools import cache
from hashlib import sha256
import json
from pathlib import Path

from ecdsa import SECP256k1, SigningKey
from ecdsa.util import sigencode_der_canonize
from fourthgraph.bsv.native_payments import p2pk_lock
from fourthgraph.bsv.script import asm, push, script_operations
from fourthgraph.bsv.spend_authorization import DEFAULT_SIGHASH
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, hash256, preimage_all

ROOT = Path(__file__).resolve().parent


def require(test, message):
    if not test:
        raise ValueError(message)


@cache
def fixture_key(owner):
    """Public deterministic fixture secrets, solely for unbroadcast local spends."""
    seed = sha256(f"4thGraph SPV Token 70 fixture/{owner}".encode()).digest()
    scalar = 1 + int.from_bytes(seed, "big") % (SECP256k1.order - 1)
    return SigningKey.from_secret_exponent(scalar, curve=SECP256k1)


@cache
def public_key(owner):
    return fixture_key(owner).verifying_key.to_string("compressed")


@cache
def owner_lock(owner):
    return p2pk_lock(public_key(owner))


@dataclass(frozen=True)
class Coin:
    role: str
    kind: str
    units: int
    owner: str
    parent: Transaction
    vout: int
    height: int

    @property
    def outpoint(self):
        return Outpoint(self.parent.txid_wire(), self.vout)

    @property
    def output(self):
        return self.parent.outputs[self.vout]

    def receipt(self):
        return {
            "role": self.role, "kind": self.kind, "outpoint": self.outpoint.text(),
            "units": self.units, "owner": self.owner, "owner_key": public_key(self.owner).hex(),
            "satoshis": self.output.value, "locking_script_hex": self.output.script.hex(),
        }


def construct(inputs, outputs):
    tx = Transaction(tuple(Input(coin.outpoint.txid, coin.vout) for coin in inputs), outputs)
    for index, coin in enumerate(inputs):
        digest = hash256(preimage_all(tx, index, coin.output.value, coin.output.script))
        der = fixture_key(coin.owner).sign_digest_deterministic(
            digest, hashfunc=sha256, sigencode=sigencode_der_canonize,
        )
        tx = tx.with_script(index, push(der + bytes([DEFAULT_SIGHASH])))
    return Transaction.parse(tx.serialize())


def bind_inputs(tx, inputs):
    actual = [Outpoint(item.txid, item.vout) for item in tx.inputs]
    expected = [coin.outpoint for coin in inputs]
    require(actual == expected and len(set(actual)) == len(actual), "input_outpoint_mismatch")
    for item, coin in zip(tx.inputs, inputs, strict=True):
        require(coin.output.script == owner_lock(coin.owner), "input_owner_lock_mismatch")
        witness = tuple(script_operations(item.script))
        require(len(witness) == 1 and witness[0][0] == len(witness[0]) - 1
                and witness[0][-1] == DEFAULT_SIGHASH, "input_authorization_shape_mismatch")


def bind_outputs(tx, outputs):
    require(tx.outputs == outputs, "ordered_output_mismatch")


def spend_request(tx, inputs, height, activation_height):
    return {
        "schema": "4thgraph.spend-request/1", "transaction_hex": tx.serialize().hex(),
        "parents": list(dict.fromkeys(coin.parent.serialize().hex() for coin in inputs)),
        "utxo_heights": [coin.height for coin in inputs], "spend_height": height,
        "activation_height": activation_height,
    }


def quantities(inputs, outputs, *, minted, burned):
    incoming = [coin.units for coin in inputs if coin.kind == "token"]
    outgoing = [coin.units for coin in outputs if coin.kind == "token"]
    require(len(incoming) <= 2 and len(outgoing) <= 2, "unsupported token slot count")
    a, b = (incoming + [0, 0])[:2]
    c, d = (outgoing + [0, 0])[:2]
    return dict(input_a=a, input_b=b, minted=minted, output_a=c, output_b=d, burned=burned)


def run_fixture(replay, replay_balance, evidence=None, regtest=None):
    profile = json.loads((ROOT / "profile.json").read_bytes())
    model = json.loads((ROOT / "lifecycle.cpn.json").read_bytes())
    places = {place["name"]: place for place in model["places"]}
    owners = profile["owners"]
    require(places.keys() == owners.keys(), "every role needs a pinned owner")

    root_roles = ("genesis-anchor", "native-fee-merge", "native-fee-transfer")
    # Synthetic funding starts the offline view. Its outputs are not claimed
    # as mined or spendable. Subsequent transactions have independently replayed inputs.
    bootstrap_outputs = tuple(Output(50_000, owner_lock(owners[role])) for role in root_roles)
    if regtest is None:
        funding = Transaction((Input(bytes(32), 0xFFFFFFFF, push(b"SPV Token 70 local fixture")),), bootstrap_outputs)
        bootstrap_admission = None
    else:
        funding, bootstrap_admission = regtest.fund(bootstrap_outputs)
    bootstrap_height = bootstrap_admission["height"] if bootstrap_admission else 200

    def coin(role, parent, vout, height):
        place = places[role]
        return Coin(role, place["type"], place["metadata"].get("quantity", 0),
                    owners[role], parent, vout, height)

    if evidence is not None:
        evidence.begin(profile, funding, bootstrap_height, bootstrap_admission)
    live = {role: coin(role, funding, i, bootstrap_height) for i, role in enumerate(root_roles)}
    rows = []
    total_minted = total_burned = 0
    for height, transition in enumerate(model["transitions"], bootstrap_height + 1):
        name = transition["name"]
        input_roles = [arc["place"] for arc in transition["inputs"]]
        output_roles = [arc["place"] for arc in transition["outputs"]]
        require(len(set(input_roles)) == len(input_roles) and set(input_roles) <= live.keys(),
                f"{name}: fixture inputs must be independently available")
        inputs = tuple(live[role] for role in input_roles)
        if evidence is not None:
            inputs = evidence.next_inputs(name, inputs)
        token_inputs = [item for item in inputs if item.kind == "token"]
        carrier_value = (sum(item.output.value for item in inputs) - 500) // max(1, len(output_roles))
        outputs = tuple(Output(carrier_value, owner_lock(owners[role])) for role in output_roles)
        if not outputs:
            outputs = (Output(0, asm("OP_0 OP_RETURN")),)
        tx = construct(inputs, outputs)
        bind_inputs(tx, inputs)
        bind_outputs(tx, outputs)
        created = tuple(coin(role, tx, vout, height) for vout, role in enumerate(output_roles))
        right_in = sum(item.units for item in inputs if item.kind == "issuance-right")
        right_out = sum(item.units for item in created if item.kind == "issuance-right")
        minted = right_in if name in ("mint-a", "mint-b") else 0
        burned = {"partial-burn": 9, "full-burn": 30}.get(name, 0)
        if name == "genesis":
            require(input_roles == ["genesis-anchor"] and not token_inputs
                    and [item.units for item in created] == [30, 40]
                    and right_out == profile["max_units"], "unexpected issuance rights")
        accounting = {"status": "checked_by_fixture_policy"} if name == "genesis" else None
        if name != "genesis":
            require(right_out == 0 and right_in == minted, "unexpected issuance-right transition")
            accounting = replay_balance(name, quantities(inputs, created, minted=minted, burned=burned))
        if name == "merge":
            require([item.role for item in token_inputs] == ["moved-a", "moved-b"]
                    and [item.parent.txid() for item in token_inputs] == [row["txid"] for row in rows[-2:]]
                    and len({item.outpoint.txid for item in token_inputs}) == 2,
                    "merge must consume both separate transfer outputs")

        script = replay(name, tx, inputs, height)
        admission = regtest.admit(tx) if regtest else None
        if admission:
            require(admission["height"] == height, "regtest mined outside the expected fixture height")
        row = {
            "stage": name, "txid": tx.txid(), "transaction_bytes": len(tx.serialize()),
            "input_script_bytes": sum(len(item.script) for item in tx.inputs),
            "output_script_bytes": sum(len(item.script) for item in tx.outputs),
            "inputs": [item.receipt() for item in inputs],
            "outputs": [item.receipt() for item in created] if created else [{
                "role": "burn-marker", "kind": "data", "outpoint": f"{tx.txid()}:0",
                "units": 0, "satoshis": 0, "locking_script_hex": tx.outputs[0].script.hex(),
            }],
            "minted_units": minted, "burned_units": burned, "script": script, "accounting": accounting,
            "proof": "unavailable", "inclusion": "unchecked", "confirmation": "unchecked",
            "outpoint_observation": "unknown", "node_acceptance": admission or "not_run",
        }
        if evidence is not None:
            evidence.stage(name, tx, inputs, created, row, admission)
            row["inclusion"] = "included"
            row["confirmation"] = "threshold_met"
            row["outpoint_observation"] = evidence.scope
            if name == "partial-burn":
                evidence.spend_update(inputs[0], evidence.blocks[tx.txid_wire()], name)
        rows.append(row)
        total_minted += minted
        total_burned += burned
        for role in input_roles:
            del live[role]
        require(not set(output_roles) & live.keys(), "fixture role already occupied")
        live.update((item.role, item) for item in created)

    terminal = {role: item.units for role, item in live.items()}
    require(terminal == {"split-a-change": 12, "split-b-change": 13, "merge-change": 5, "r1-change": 1}
            and total_minted == 70 and total_burned == 39, "terminal supply mismatch")

    # Compare a separate one-input/no-change transfer using an unconsumed
    # branch of the fixture. Its hypothetical spend never updates the main graph.
    original = live["split-a-change"]
    expected_outputs = (Output(5_000, owner_lock("r2")),)
    tx = construct((original,), expected_outputs)
    no_change = Coin("control-r2", "token", original.units, "r2", tx, 0, height + 1)
    bind_inputs(tx, (original,))
    bind_outputs(tx, expected_outputs)
    script = replay("single-input-no-change", tx, (original,), height + 1)
    accounting = replay_balance("single-input-no-change",
                                quantities((original,), (no_change,), minted=0, burned=0))

    controls = {
        "single_input_no_change": {
            "input": original.receipt(), "output": no_change.receipt(), "script": script, "accounting": accounting,
            "scope": "independent alternative; excluded from main supply",
        },
    }
    # Modify only inert supplied evidence, never a signed transaction.
    equal_slot = coin("split-a-change", original.parent, 0, original.height)
    try:
        bind_inputs(tx, (equal_slot,))
    except ValueError as error:
        require(str(error) == "input_outpoint_mismatch", "unexpected wrong-outpoint verdict")
        controls["wrong_outpoint_reference"] = "input_outpoint_mismatch"
    else:
        raise ValueError("fixture accepted a sibling outpoint reference")
    # The signed graph counts each transaction once. Script sizes are subsets of wire bytes.
    measures = {field: sum(row[field] for row in rows)
                for field in ("transaction_bytes", "input_script_bytes", "output_script_bytes")}
    measures["bootstrap_transaction_bytes"] = len(funding.serialize())
    measures["proof_bytes"] = None
    return {
        "bundle_measurement": measures,
        "bootstrap_admission": bootstrap_admission,
        "chain_view": evidence.view() if evidence is not None else None,
        "policy_id": profile["policy_id"], "asset_id": profile["asset_id"],
        "proof_profile": profile["proof_profile"], "funding_txid": funding.txid(),
        "transactions": rows, "controls": controls,
        "recipients": evidence.recipients if evidence is not None else None,
        "supply": {"minted": total_minted, "burned": total_burned,
                   "remaining": sum(terminal.values()), "terminal": terminal},
    }
