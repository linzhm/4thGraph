"""Prepare and assemble native funding and issuance for an approved Demo-70 deployment."""

from dataclasses import dataclass
from hashlib import new, sha256

from lifecycle import integer, public_key, select_parent, wire
from managed_lifecycle import SIGHASH, companion_funding, signing_request, validate_assembly
from proof_lineage import MANAGED_STATE, POLICY_SCHEMA, parse_outpoint, token_state
from shared.script import asm, push
from shared.transaction import Input, Output, Transaction, preimage_all


def p2pkh(owner):
    owner_hash = new("ripemd160", sha256(owner).digest()).digest()
    return asm("OP_DUP OP_HASH160") + push(owner_hash) + asm("OP_EQUALVERIFY OP_CHECKSIG")


def approved_output(output, pinned):
    if (output.value != integer(pinned["satoshis"], minimum=1)
            or sha256(output.script).digest() != wire(pinned["script_sha256"], 32)):
        raise ValueError("output does not match the locally approved deployment Script and amount")
    return output


def build_funding(config, request, previous, verifier_sats):
    owner = public_key(request["owner"])
    if previous.script != p2pkh(owner):
        raise ValueError("funding owner does not match the selected P2PKH output")
    destination = request["destination"]
    if destination == "anchor":
        pinned = config["issuance"]["anchor"]
    elif destination == "verifier":
        pinned = {"script_sha256": config["verifier_lock_sha256"], "satoshis": verifier_sats}
    else:
        raise ValueError("expected an anchor or verifier funding destination")
    fee = integer(request["fee_satoshis"], minimum=1)
    output = Output(integer(previous.value - fee, minimum=1), wire(request["output_script"]))
    return owner, "funder", (approved_output(output, pinned),)


def build_issuance(config, request, parent, vout):
    approved = config["issuance"]
    issuer = public_key(approved["issuer_key"])
    anchor = parse_outpoint(config["anchor"])
    rights = approved["rights"]
    mints = approved["mint_outputs"]
    if len(rights) != 1 or len(mints) != 1:
        raise ValueError("expected the managed Demo-70 deployment's single issuance right")
    if request["stage"] == "rights":
        if (parent.txid_wire(), vout) != anchor:
            raise ValueError("the issuance rights must spend the exact approved anchor")
        approved_output(parent.outputs[vout], approved["anchor"])
        planned = rights
    elif request["stage"] == "mint":
        if (vout != 0 or len(parent.inputs) != 1 or len(parent.outputs) != 1
                or (parent.inputs[0].txid, parent.inputs[0].vout) != anchor):
            raise ValueError("the mint must spend the exact right created by the approved anchor")
        approved_output(parent.outputs[vout], rights[vout])
        planned = mints
    else:
        raise ValueError("expected an issuance stage of rights or mint")
    scripts = request["output_scripts"]
    if not isinstance(scripts, list) or len(scripts) != len(planned):
        raise ValueError("expected the ordered issuance output Scripts")
    outputs = tuple(approved_output(Output(pinned["satoshis"], wire(script)), pinned)
                    for script, pinned in zip(scripts, planned, strict=True))
    if request["stage"] == "mint":
        state = token_state(outputs[0], wire(config["token_code_sha256"], 32), managed=True)
        if state["frozen"] or state["units"] != 30:
            raise ValueError("expected an active 30-unit issuance output")
    return issuer, "issuer", outputs


@dataclass(frozen=True)
class DeploymentPrepared:
    name: str
    policy_digest: bytes
    parent: Transaction
    transaction: Transaction
    signer: bytes
    role: str
    preimage: bytes
    fee: int
    requires_proof = False

    @classmethod
    def build(cls, config, name, request):
        if (config["schema"] != POLICY_SCHEMA or config.get("state_encoding") != MANAGED_STATE
                or config.get("network") not in ("regtest", "testnet")):
            raise ValueError("expected an explicit managed Demo-70 P2PKH funding policy")
        signed_funding, verifier_sats = companion_funding(config)
        if not signed_funding:
            raise ValueError("expected an explicit managed Demo-70 P2PKH funding policy")
        coin = select_parent(request["input"])
        previous = coin.parent.outputs[coin.vout]
        policy = wire(config["profile_sha256"], 32)
        if name == "fund":
            signer, role, outputs = build_funding(config, request, previous, verifier_sats)
        else:
            signer, role, outputs = build_issuance(config, request, coin.parent, coin.vout)
        fee = integer(previous.value - sum(output.value for output in outputs), minimum=1)
        draft = Transaction((Input(coin.parent.txid_wire(), coin.vout),), outputs)
        return cls(name, policy, coin.parent, draft, signer, role, preimage_all(draft, 0, previous.value, previous.script), fee)

    def signer_request(self):
        result = signing_request(self.name, self.policy_digest, self.transaction, ((self.role, self.signer),), (self.preimage,))
        item = self.transaction.inputs[0]
        result["roles"][0]["outpoint"] = f"{item.txid[::-1].hex()}:{item.vout}"
        result["outputs"] = [{"vout": i, "satoshis": out.value, "script_sha256": sha256(out.script).hexdigest()}
                             for i, out in enumerate(self.transaction.outputs)]
        result["fee_satoshis"] = self.fee
        return result

    def proving_request(self):
        return None

    def assemble(self, config, signatures, proof, signals, context):
        if not isinstance(signatures, dict) or signatures.keys() != {self.role}:
            raise ValueError(f"expected the external {self.role} signature")
        approval = wire(signatures[self.role])
        if not 8 <= len(approval) <= 72:
            raise ValueError("expected a raw DER signature without a sighash byte")
        suffix = (self.signer,) if self.name == "fund" else (self.policy_digest, self.preimage)
        script = b"".join(map(push, (approval + SIGHASH, *suffix)))
        return validate_assembly(config, context, self.transaction.with_script(0, script), (self.parent,))
