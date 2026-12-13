"""Operator-facing Two-Slot request construction and signed-wire validation."""

from dataclasses import dataclass, replace
from hashlib import sha256

from burn_receipt import BurnReceipt
from mint_events import compressed_key
from prepared_lifecycle import Action, Policy, Previous
from prepared_lifecycle_wire import ACTIVE, BURN, FREEZE, FROZEN, ISSUANCE, MINT, TRANSFER, UNFREEZE, State
from shared.chain_gang import validate_at_heights
from shared.script import push
from shared.transaction import Transaction, hash256, preimage_all
from snarkjs_adapter import load_artifacts, load_verification_key
from statement import AssetDescriptor


ACTIONS = {"issue": MINT, "transfer": TRANSFER, "freeze": FREEZE, "unfreeze": UNFREEZE, "burn": BURN}
STATE_KINDS = {"active": ACTIVE, "frozen": FROZEN}
POLICY_SCHEMA = "spv-token.two-slot-policy/1"
PROOF_SCHEMA = "spv-token.two-slot-proving-request/1"


def wire(value, size=None):
    if not isinstance(value, str) or any(c not in "0123456789abcdefABCDEF" for c in value):
        raise ValueError("expected hexadecimal data")
    result = bytes.fromhex(value)
    if size is not None and len(result) != size:
        raise ValueError(f"expected {size} bytes of hexadecimal data")
    return result


def integer(value, *, minimum=0, maximum=(1 << 64) - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"expected an integer between {minimum} and {maximum}")
    return value


def public_key(value):
    return compressed_key(wire(value, 33))


def coin(value, *, active_only=False):
    if value is None:
        return State()
    kind = value.get("kind", "active")
    if kind not in STATE_KINDS or active_only and kind != "active":
        raise ValueError("expected a supported token state")
    state = State(STATE_KINDS[kind], integer(value["units"], minimum=1), owner=public_key(value["owner"]))
    state.encode()
    return state


def parse_policy(value):
    if value["schema"] != POLICY_SCHEMA or value["network"] not in {"regtest", "testnet"}:
        raise ValueError("expected a Two-Slot policy with an explicit regtest or testnet network")
    if value["verification_key"]["nPublic"] != 2:
        raise ValueError("Two-Slot requires two public inputs")
    asset = value["asset"].copy()
    for name, length in (("issuance_outpoint", 36), ("reserve_asset", 32), ("policy_id", 32)):
        asset[name] = wire(asset[name], length)
    policy = Policy(AssetDescriptor(**asset), load_verification_key(value["verification_key"]),
                    public_key(value["issuer"]), public_key(value["manager"]), value["layout"])
    policy.asset.encode()
    if sha256(policy.verifier).digest() != wire(value["verifier_lock_sha256"], 32):
        raise ValueError("compiled verifier does not match the pinned Script digest")
    return policy


def select_parent(value):
    transaction = Transaction.parse(wire(value["transaction"]))
    position = integer(value["vout"], maximum=len(transaction.outputs) - 1)
    source = value.get("companion")
    return Previous(transaction, position, Transaction.parse(wire(source)) if source is not None else None)


def make_action(policy, name, request, parents):
    states = tuple(policy.state(parent) for parent in parents)
    if name == "issue":
        if states[0].kind != ISSUANCE or states[1] != State():
            raise ValueError("issuance requires the issuance coin and one ordinary fee coin")
        amount = integer(request["units"], minimum=1)
        total = integer(states[0].units + amount)
        nonce = integer(states[0].nonce + 1)
        event = wire(request["deposit_event"], 32)
        if not any(event):
            raise ValueError("issuance requires a nonzero source deposit event")
        outputs = State(ISSUANCE, total, nonce), State(ACTIVE, amount, owner=public_key(request["owner"]))
        return Action(MINT, outputs, (policy.issuer,) * 2, event=event)

    if name in {"freeze", "unfreeze"}:
        slots = request["slots"]
        if not isinstance(slots, list) or not slots or len(slots) > 2 or any(
                type(i) is not int or not 0 <= i < 2 for i in slots) or len(set(slots)) != len(slots):
            raise ValueError("expected distinct management slots from 0 to 1")
        before, after = (ACTIVE, FROZEN) if name == "freeze" else (FROZEN, ACTIVE)
        if any(state.kind not in (ACTIVE, FROZEN) for state in states) or any(
                states[i].kind != before for i in slots):
            raise ValueError("selected token slot has the wrong management state")
        outputs = tuple(replace(state, kind=after) if i in slots else state for i, state in enumerate(states))
        return Action(ACTIONS[name], outputs, (policy.manager,) * 2, mask=sum(1 << i for i in slots))

    if any(state.kind != ACTIVE for state in states):
        raise ValueError("this Two-Slot operation requires two active input tokens")
    successors = request["outputs"]
    if not isinstance(successors, list) or len(successors) != 2:
        raise ValueError("expected exactly two successor slots")
    outputs = tuple(coin(value, active_only=True) for value in successors)
    roles = tuple(state.owner for state in states)
    burn = None
    if name == "burn":
        spec = request["burn"]
        burn = BurnReceipt(policy.asset.asset_id(), policy.asset.reserve_domain, wire(spec["recipient"], 20),
                           integer(spec["units"], minimum=1), integer(spec.get("fee", 0)))
        burn.output()
    elif any(state.kind != ACTIVE for state in outputs):
        raise ValueError("ordinary Two-Slot transfer requires two positive outputs")
    if sum(state.units for state in states) != sum(state.units for state in outputs) + (burn.quantity if burn else 0):
        raise ValueError("token amounts do not conserve within the requested transition")
    return Action(ACTIONS[name], outputs, roles, burn=burn)


@dataclass(frozen=True)
class Prepared:
    policy: Policy
    name: str
    companion: Transaction
    verifier: Transaction
    parents: tuple
    action: Action
    transaction: Transaction
    openings: tuple
    statement: bytes
    public: tuple

    @property
    def policy_digest(self):
        return self.policy.digest

    @classmethod
    def build(cls, configuration, name, request):
        policy = parse_policy(configuration)
        companion = Transaction.parse(wire(request["companion"]))
        verifier = Transaction.parse(wire(request["verifier"]))
        if (len(companion.outputs) != 1 or companion.outputs[0].script != policy.companion
                or len(verifier.outputs) != 1 or verifier.outputs[0].script != policy.verifier):
            raise ValueError("funding parents do not match the pinned verifier and companion")
        if not isinstance(request["inputs"], list) or len(request["inputs"]) != 2:
            raise ValueError("Two-Slot requires exactly two business inputs")
        parents = tuple(select_parent(value) for value in request["inputs"])
        action = make_action(policy, name, request, parents)
        tx = policy.draft(companion, verifier, parents, action)
        if len({item.outpoint() for item in tx.inputs}) != len(tx.inputs):
            raise ValueError("duplicate transaction input")
        openings = tuple(policy.opening(item) for item in parents)
        statement = policy.statement(openings, action)
        digest = hash256(statement)
        public = int.from_bytes(digest[:16], "big"), int.from_bytes(digest[16:], "big")
        return cls(policy, name, companion, verifier, parents, action, tx, openings, statement, public)

    def funding_signatures(self):
        for index, item in enumerate(self.parents, 2):
            if item.source is None:
                previous = item.parent.outputs[item.vout]
                script = previous.script
                if len(script) != 35 or script[:1] != b"\x21" or script[-1:] != b"\xac":
                    raise ValueError("this profile requires P2PK for standalone funding inputs")
                key = compressed_key(script[1:-1])
                preimage = preimage_all(self.transaction, index, previous.value, script)
                yield {"vin": index, "key": key.hex(), "digest": hash256(preimage).hex()}

    def signer_request(self):
        digest = self.policy.verifier_digest(self.transaction, self.verifier).hex()
        return {
            "action": self.name, "unsigned_transaction": self.transaction.serialize().hex(),
            "asset_id": self.policy.asset.asset_id().hex(),
            "policy_digest": self.policy.digest.hex(),
            "roles": [{"slot": index, "key": key.hex(), "digest": digest, "der_bytes": 70}
                      for index, key in enumerate(self.action.roles)],
            "funding": list(self.funding_signatures()),
        }

    def proving_request(self):
        return {
            "schema": PROOF_SCHEMA,
            "statement": self.statement.hex(),
            "parent_witness": b"".join(item.private for item in self.openings).hex(),
            "public_signals": [str(value) for value in self.public],
        }

    def assemble(self, config, signatures, proof_json, signals, context):
        key, public, proof = load_artifacts(config["verification_key"], proof_json, signals)
        if self.policy.key != key or public != self.public:
            raise ValueError("proof public signals do not match the configured policy and request")
        if "statement" in proof_json and wire(proof_json["statement"]) != self.statement:
            raise ValueError("proof artifact commits to a different statement")
        roles = signatures["roles"]
        if not isinstance(roles, list) or len(roles) != 2:
            raise ValueError("expected two role signatures")
        approvals = tuple(wire(signature, 70) for signature in roles)
        requested = {str(row["vin"]) for row in self.funding_signatures()}
        provided = signatures["funding"]
        if not isinstance(provided, dict) or set(provided) != requested:
            raise ValueError("funding signatures do not match the requested inputs")
        callbacks = tuple((lambda _digest, signature=wire(provided[str(i)]): signature)
                          if str(i) in provided else None for i in (2, 3))
        transaction = self.policy.witness(self.transaction, self.companion, self.verifier, self.parents,
                                          self.action, proof, self.openings, approvals, callbacks)
        parents = (self.companion, self.verifier, *(item.parent for item in self.parents))
        spend_height = integer(context["spend_height"], minimum=1, maximum=(1 << 32) - 1)
        activation_height = integer(config["chronicle_activation_height"], maximum=spend_height)
        heights = tuple(integer(height, maximum=spend_height) for height in context["input_heights"])
        if len(heights) != len(transaction.inputs):
            raise ValueError("expected one creation height per actual input")
        validate_at_heights(transaction, tuple(dict.fromkeys(parents)), spend_height=spend_height,
                            activation_height=activation_height, utxo_heights=heights)
        return transaction


def expected_output(policy, expectation):
    if "burn" in expectation:
        burn = expectation["burn"]
        return BurnReceipt(policy.asset.asset_id(), policy.asset.reserve_domain, wire(burn["recipient"], 20),
                           integer(burn["units"], minimum=1), integer(burn.get("fee", 0))).output()
    state = coin(expectation["coin"])
    if state.kind not in (ACTIVE, FROZEN):
        raise ValueError("the intended receipt must specify a real token or burn output")
    return state.output(policy.digest)
