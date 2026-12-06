"""Prepare and assemble single-coin Demo-70 spends."""

from dataclasses import dataclass
from hashlib import sha256
import json

from lifecycle import integer, public_key, select_parent, wire
from operator_values import FEE_FROM_TOKEN_SATS
from proof_lineage import ACTIVE_STATE, BURN_DOMAIN, MANAGED_STATE, MAX_UINT32, POLICY_SCHEMA, parse_outpoint, token_state
from shared.chain_gang import validate_at_heights
from shared.pushtx import PUBLIC
from shared.script import asm, push
from shared.transaction import FORKID, SIGHASH_ALL, Input, Output, Transaction, hash256, preimage_all


MANAGEMENT_ACTIONS = {"freeze": b"FZ", "unfreeze": b"UF"}
PROOF_SCHEMA = "spv-token.demo70-same-spend-proving-request/1"
FIELDS = ("policy_hash_hi128", "policy_hash_lo128", "forkid_all_digest_hi128", "forkid_all_digest_lo128")
# Affine proof and residue, G1 cofactor preimages, and the claimed folded VK point.
PROOF_PACKET_BYTES = (8 + 12 + 4 + 2) * 48
VERIFIER_SATS = 1000
CHANGE_SATS = 1200
SIGHASH = bytes([FORKID | SIGHASH_ALL])
SEPARATOR = asm("OP_CODESEPARATOR")


def companion_funding(config):
    profile = config.get("profile", {})
    if profile.get("companion_funding") != "signed-p2pkh-v1":
        return False, VERIFIER_SATS
    raw = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    if sha256(raw).digest() != wire(config["profile_sha256"], 32):
        raise ValueError("the signed funding profile does not match the pinned policy digest")
    return True, integer(profile["proof_funding_satoshis"], minimum=1, maximum=2_100_000_000_000_000)


def funding_lock(transaction, digest, *, signed=False, satoshis=VERIFIER_SATS):
    if len(transaction.inputs) != 1 or len(transaction.outputs) != 1:
        raise ValueError("expected the managed profile's single-output verifier funding parent")
    previous_input = transaction.inputs[0]
    output = transaction.outputs[0]
    script = previous_input.script if signed else b""
    if signed and not 0 < len(script) < 128:
        raise ValueError("expected a signed verifier funding input with a short Script")
    expected = Transaction((Input(previous_input.txid, previous_input.vout, script),), (Output(satoshis, output.script),))
    if transaction != expected or sha256(output.script).digest() != digest:
        raise ValueError("verifier funding parent does not match the pinned value, layout and Script")
    # Both compressed keys are consumed at the final CODESEPARATOR.
    sponsor = public_key(output.script[-69:-36].hex())
    suffix = push(sponsor) + asm("OP_CHECKSIGVERIFY") + push(PUBLIC) + asm("OP_CHECKSIG")
    if not output.script.endswith(SEPARATOR + suffix):
        raise ValueError("verifier Script is missing its funding signature suffix")
    return sponsor, suffix


def successor(code, owner, units, satoshis, *, frozen=False):
    state = owner + bytes([units | (0x80 if frozen else 0)])
    return Output(integer(satoshis, minimum=1), push(state) + SEPARATOR + code)


def transition(config, name, request, current, previous, code):
    owner = public_key(current["owner"])
    units = current["units"]
    available = previous.value - FEE_FROM_TOKEN_SATS
    if name in MANAGEMENT_ACTIONS:
        if config["state_encoding"] != MANAGED_STATE:
            raise ValueError("management is disabled for this Demo-70 profile")
        if current["frozen"] != (name == "unfreeze"):
            raise ValueError(f"cannot {name} a token in its current state")
        next_token = successor(code, owner, units, available, frozen=name == "freeze")
        return MANAGEMENT_ACTIONS[name], (next_token,), public_key(config["manager_key"]), "manager"
    if name not in ("transfer", "burn"):
        raise ValueError("expected a supported single-coin Demo-70 spend")
    if current.get("frozen"):
        raise ValueError("a frozen token cannot be transferred or burned")
    if name == "burn":
        spec = request["burn"]
        if not isinstance(spec, dict) or spec.keys() != {"units"}:
            raise ValueError("expected the exact burn unit amount")
        amount = integer(spec["units"], minimum=1, maximum=units)
        remaining = units - amount
        if remaining:
            refund = successor(code, owner, remaining, available)
        else:
            refund = Output(integer(available, minimum=1), push(owner) + asm("OP_CHECKSIG"))
        action = bytes([amount])
        record = BURN_DOMAIN + wire(config["profile_sha256"], 32) + action
        return action, (refund, Output(0, asm("OP_0 OP_RETURN") + push(record))), owner, "holder"
    recipient = public_key(request["recipient"]["owner"])
    amount = integer(request["recipient"]["units"], minimum=1, maximum=units)
    change = units - amount
    outputs = (successor(code, recipient, amount, available - (CHANGE_SATS if change else 0)),)
    if change:
        outputs += (successor(code, owner, change, CHANGE_SATS),)
    return recipient + bytes([amount]), outputs, owner, "holder"


def signing_request(name, policy_digest, transaction, authorizations, preimages):
    return {"action": name, "policy_digest": policy_digest.hex(),
            "unsigned_transaction": transaction.serialize().hex(),
            "roles": [{"vin": i, "role": role, "key": key.hex(), "digest": hash256(preimage).hex(),
                       "sighash": SIGHASH.hex()}
                      for i, ((role, key), preimage) in enumerate(zip(authorizations, preimages, strict=True))]}


def proving_request(policy_digest, verifier_digest, transaction, preimage, *, schema=PROOF_SCHEMA):
    statement = policy_digest + hash256(preimage)
    signals = [str(int.from_bytes(statement[offset:offset + 16], "big")) for offset in range(0, 64, 16)]
    witness = {**dict(zip(FIELDS, signals, strict=True)), "preimage": list(preimage),
               "ordered_prevouts": list(b"".join(txin.outpoint() for txin in transaction.inputs))}
    return {"schema": schema, "policy_digest": policy_digest.hex(), "verifier_lock_sha256": verifier_digest.hex(),
            "public_signals": signals, "witness": witness}


def assembly_material(signatures, roles, proof, signals, proving):
    if signals != proving["public_signals"]:
        raise ValueError("proof public signals do not match this transaction")
    if not isinstance(signatures, dict) or signatures.keys() != set(roles):
        raise ValueError(f"expected external {' and '.join(roles)} signatures")
    der = tuple(wire(signatures[name]) for name in roles)
    if not all(8 <= len(signature) <= 72 for signature in der):
        raise ValueError("expected raw DER signatures without a sighash byte")
    return (tuple(signature + SIGHASH for signature in der), wire(proof["packet"], PROOF_PACKET_BYTES),
            bytes(proving["witness"]["ordered_prevouts"]))


def validate_assembly(config, context, signed, parents):
    height = integer(context["spend_height"], minimum=1, maximum=MAX_UINT32)
    activation = integer(config["chronicle_activation_height"], maximum=height)
    heights = tuple(integer(h, minimum=activation, maximum=height) for h in context["input_heights"])
    if len(heights) != len(signed.inputs):
        raise ValueError("expected one creation height per actual input")
    validate_at_heights(signed, parents, spend_height=height, activation_height=activation, utxo_heights=heights)
    return signed


@dataclass(frozen=True)
class ManagedPrepared:
    name: str
    policy_digest: bytes
    verifier_digest: bytes
    parents: tuple[Transaction, Transaction]
    transaction: Transaction
    action: bytes
    token_signer: bytes
    token_role: str
    sponsor: bytes
    preimages: tuple[bytes, bytes]

    @classmethod
    def build(cls, config, name, request):
        encoding = config.get("state_encoding")
        if (config["schema"] != POLICY_SCHEMA or encoding not in (MANAGED_STATE, ACTIVE_STATE)
                or config.get("network") not in ("regtest", "testnet")):
            raise ValueError("expected an explicit Demo-70 policy and regtest or testnet network")
        parse_outpoint(config["anchor"])
        policy_digest = wire(config["profile_sha256"], 32)
        token_digest = wire(config["token_code_sha256"], 32)
        verifier_digest = wire(config["verifier_lock_sha256"], 32)
        token = select_parent(request["token"])
        previous = token.parent.outputs[token.vout]
        current = token_state(previous, token_digest, managed=encoding == MANAGED_STATE,
                              active_only=encoding == ACTIVE_STATE)
        code = previous.script[36:]
        action, outputs, token_signer, role = transition(config, name, request, current, previous, code)
        verifier = Transaction.parse(wire(request["verifier"]))
        signed_funding, verifier_sats = companion_funding(config)
        sponsor, suffix = funding_lock(verifier, verifier_digest, signed=signed_funding, satoshis=verifier_sats)
        inputs = Input(token.parent.txid_wire(), token.vout), Input(verifier.txid_wire(), 0)
        if inputs[0] == inputs[1]:
            raise ValueError("token and verifier must spend distinct outpoints")
        draft = Transaction(inputs, outputs)
        preimages = preimage_all(draft, 0, previous.value, code), preimage_all(draft, 1, verifier_sats, suffix)
        return cls(name, policy_digest, verifier_digest, (token.parent, verifier), draft, action, token_signer,
                   role, sponsor, preimages)

    def signer_request(self):
        authorizations = ((self.token_role, self.token_signer), ("sponsor", self.sponsor))
        return signing_request(self.name, self.policy_digest, self.transaction, authorizations, self.preimages)

    def proving_request(self):
        return proving_request(self.policy_digest, self.verifier_digest, self.transaction, self.preimages[1])

    def assemble(self, config, signatures, proof, signals, context):
        (role_signature, sponsor_signature), packet, prevouts = assembly_material(
            signatures, (self.token_role, "sponsor"), proof, signals, self.proving_request())
        token_script = b"".join(map(push, (role_signature, self.policy_digest, self.action,
                                           self.parents[1].serialize(), prevouts, self.preimages[0])))
        proof_script = push(sponsor_signature) + push(self.preimages[1]) + push(packet)
        signed = self.transaction.with_script(0, token_script).with_script(1, proof_script)
        return validate_assembly(config, context, signed, self.parents)
