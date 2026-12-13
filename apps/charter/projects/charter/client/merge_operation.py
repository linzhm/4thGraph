"""Prepare and assemble the Demo-70 merge of two independently transferred coins."""

from dataclasses import dataclass

from lifecycle import integer, public_key, select_parent, wire
from managed_lifecycle import (CHANGE_SATS, VERIFIER_SATS, assembly_material, funding_lock, proving_request,
                               signing_request, successor, validate_assembly)
from proof_lineage import ACTIVE_STATE, POLICY_SCHEMA, parse_outpoint, token_state
from shared.script import push
from shared.transaction import Input, Transaction, preimage_all


PROOF_SCHEMA = "spv-token.demo70-merge-proving-request/1"
ROLES = "holder-left", "holder-right", "sponsor"
MERGE_TOKEN_FEE = 500


@dataclass(frozen=True)
class MergePrepared:
    policy_digest: bytes
    verifier_digest: bytes
    parents: tuple[Transaction, Transaction, Transaction]
    transaction: Transaction
    recipient_state: bytes
    signers: tuple[bytes, bytes, bytes]
    preimages: tuple[bytes, bytes, bytes]

    @classmethod
    def build(cls, config, name, request):
        if (name != "merge" or config["schema"] != POLICY_SCHEMA or config.get("state_encoding") != ACTIVE_STATE
                or config.get("issuance_right_count") != 2 or config.get("network") not in ("regtest", "testnet")
                or "merge_verifier_lock_sha256" not in config):
            raise ValueError("expected an explicit merge-enabled active Demo-70 policy")
        parse_outpoint(config["anchor"])
        policy_digest = wire(config["profile_sha256"], 32)
        code_digest = wire(config["token_code_sha256"], 32)
        verifier_digest = wire(config["merge_verifier_lock_sha256"], 32)
        selections = request["inputs"]
        if not isinstance(selections, list) or len(selections) != 2:
            raise ValueError("merge requires two ordered token inputs")
        left, right = (select_parent(value) for value in selections)
        parents = left.parent, right.parent
        for coin in (left, right):
            parent = coin.parent
            if coin.vout != 0 or parent.version != 2 or parent.locktime or len(parent.inputs) != 2 or len(parent.outputs) != 1:
                raise ValueError("each merge input must select vout 0 of a no-change proof payment")
        previous = tuple(parent.outputs[0] for parent in parents)
        verifier = Transaction.parse(wire(request["verifier"]))
        sponsor, suffix = funding_lock(verifier, verifier_digest)
        parents += (verifier,)
        inputs = tuple(Input(parent.txid_wire(), 0) for parent in parents)
        if len({txin.outpoint() for txin in inputs}) != len(inputs):
            raise ValueError("merge requires distinct holder and verifier outpoints")

        states = tuple(token_state(output, code_digest, managed=False, active_only=True) for output in previous)
        owners = tuple(public_key(state["owner"]) for state in states)
        total = integer(sum(state["units"] for state in states), maximum=70)
        recipient = public_key(request["recipient"]["owner"])
        units = integer(request["recipient"]["units"], minimum=1, maximum=total)
        change = total - units
        available = sum(output.value for output in previous) - MERGE_TOKEN_FEE
        code = previous[0].script[36:]
        outputs = (successor(code, recipient, units, available - (CHANGE_SATS if change else 0)),)
        if change:
            outputs += (successor(code, owners[0], change, CHANGE_SATS),)

        draft = Transaction(inputs, outputs)
        preimages = (preimage_all(draft, 0, previous[0].value, code),
                     preimage_all(draft, 1, previous[1].value, code),
                     preimage_all(draft, 2, VERIFIER_SATS, suffix))
        return cls(policy_digest, verifier_digest, parents, draft, recipient + bytes([units]), (*owners, sponsor), preimages)

    def signer_request(self):
        result = signing_request("merge", self.policy_digest, self.transaction,
                                 zip(ROLES, self.signers, strict=True), self.preimages)
        for role, txin in zip(result["roles"], self.transaction.inputs, strict=True):
            role["outpoint"] = f"{txin.txid[::-1].hex()}:{txin.vout}"
        result["outputs"] = [
            {"vout": i, "owner": output.script[1:34].hex(), "units": output.script[34], "satoshis": output.value}
            for i, output in enumerate(self.transaction.outputs)
        ]
        result["fee_satoshis"] = MERGE_TOKEN_FEE + VERIFIER_SATS
        return result

    def proving_request(self):
        return proving_request(self.policy_digest, self.verifier_digest, self.transaction, self.preimages[2],
                               schema=PROOF_SCHEMA)

    def assemble(self, config, signatures, proof, signals, context):
        approvals, packet, prevouts = assembly_material(signatures, ROLES, proof, signals, self.proving_request())
        verifier = self.parents[2].serialize()
        signed = self.transaction
        for index in (0, 1):
            counterpart = self.parents[1 - index].serialize()
            witness = (approvals[index], self.policy_digest, self.recipient_state, counterpart, bytes([index]),
                       verifier, prevouts, self.preimages[index])
            signed = signed.with_script(index, b"".join(map(push, witness)))
        signed = signed.with_script(2, push(approvals[2]) + push(self.preimages[2]) + push(packet))
        return validate_assembly(config, context, signed, self.parents)
