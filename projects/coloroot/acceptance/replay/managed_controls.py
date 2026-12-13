"""Replay CR04 management and payment with deterministic signature-only companions."""

import argparse
from dataclasses import dataclass, replace
from hashlib import new, sha256
import json
import lzma
import os
from pathlib import Path

from fourthgraph.benchmark.validation import Node, chain_verdict
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.script import asm, push
from projects.coloroot.protocol.spend import UTXO, build_spend, signing_preimage, signing_request
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, blob, hash256
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.replay.workflow import TestKeys

from projects.coloroot.protocol.managed import (
    ManagedSettlementPolicy, managed_script_code, managed_token_output, open_managed_token, prepare_management,
)
from projects.coloroot.protocol.token import SIGHASH, proof_field_hash


FORTH = Path(__file__).resolve().parents[2] / "forth"
FEE_SATS = 1_000
TOKEN_SATS = 6_000
ACTIONS = {"transfer": b"\x00", "freeze": b"\x01", "unfreeze": b"\x02"}
PACKET = push(b"CR04 signature-only fixture")


@dataclass(frozen=True)
class Case:
    tx: Transaction
    previous: tuple[UTXO, ...]
    action: str
    check: str
    failing_vins: tuple[int, ...] = ()
    passing_control: str | None = None


class ManagedFixture:
    def __init__(self):
        self.keys = TestKeys()
        self.constructor = ScriptBuilder.from_file(FORTH / "managed-constructor.fth")
        owner_hash = new("ripemd160", sha256(self.keys.public["settle"]).digest()).digest()
        self.sponsor_lock = p2pkh_lock(owner_hash)
        self.companion_code = push(self.keys.public["review"]) + asm("OP_CHECKSIGVERIFY OP_1")
        # Keep the three-push witness shape and verify the first, actual signature.
        self.companion_lock = asm("OP_2DROP OP_CODESEPARATOR") + self.companion_code
        self.batch = self.funding("six verifier slots", *(Output(0, self.companion_lock) for _ in range(6)))
        self.policy = ManagedSettlementPolicy(
            anchor=Outpoint(sha256(b"CR04 synthetic anchor").digest(), 0),
            rule_id=sha256(b"CR04 managed covenant fixture").digest(),
            verifier_funding_txid=self.batch.txid_wire(),
            manager_key=self.keys.public["operator"],
            proof_lock_hash=proof_field_hash(self.companion_lock),
        )
        self.foreign_policy = replace(self.policy, anchor=Outpoint(sha256(b"different synthetic anchor").digest(), 0))

    @staticmethod
    def funding(label, *outputs):
        return Transaction((Input(sha256(f"CR04 synthetic: {label}".encode()).digest(), 0),), outputs)

    def token(self, owner, *, frozen=False, sats=TOKEN_SATS, policy=None):
        return managed_token_output(policy or self.policy, self.keys.public[owner], sats, frozen=frozen)

    def previous(self, label, token, slot):
        sponsor = self.funding(label, Output(50_000, self.sponsor_lock))
        return token, UTXO(sponsor, 0), UTXO(self.batch, slot)

    def draft(self, previous, output):
        return build_spend(previous, (output, Output(50_000 - FEE_SATS, self.sponsor_lock)))

    def sign(self, request, key_name):
        return self.keys.sign(replace(request, authorizer=key_name))

    def native(self, draft, previous, action, authorizer):
        """Sign the wire candidate even when the management SDK would reject it."""
        codes = managed_script_code(), self.sponsor_lock, self.companion_code
        signers = authorizer, "settle", "review"
        requests = tuple(signing_request(
            "cr04-native-fixture", draft, vin, prevout, signer, self.keys.public[signer], SIGHASH, code
        ) for vin, (prevout, signer, code) in enumerate(zip(previous, signers, codes, strict=True)))
        holder, sponsor, companion = requests
        unlock = self.constructor.emit(
            "cr04-holder-unlock", b"".join(txin.outpoint() for txin in draft.inputs), b"",
            previous[1].parent.serialize(), b"".join(output.serialize() for output in draft.outputs),
            ACTIONS[action], signing_preimage(draft, 0, previous[0], codes[0], SIGHASH), self.keys.sign(holder),
        )
        sponsor_unlock = push(self.keys.sign(sponsor) + bytes([SIGHASH])) + push(sponsor.public_key)
        companion_unlock = (push(self.keys.sign(companion) + bytes([SIGHASH]))
                            + push(signing_preimage(draft, 2, previous[2], codes[2], SIGHASH)) + PACKET)
        return draft.with_script(0, unlock).with_script(1, sponsor_unlock).with_script(2, companion_unlock)

    def prepare(self, previous, action):
        return prepare_management(
            policy=self.policy, action=action, token=previous[0], sponsor=previous[1], companion=previous[2],
            fee_sats=FEE_SATS, sponsor_key=self.keys.public["settle"], companion_key=self.keys.public["review"],
        )

    def assemble(self, prepared, *, public_signals=None):
        return prepared.assemble(
            manager_signature=self.sign(prepared.manager_request, "operator"),
            sponsor_signature=self.sign(prepared.sponsor_request, "settle"),
            companion_signature=self.sign(prepared.companion_request, "review"),
            proof_packet=PACKET,
            proof_public_signals=prepared.public_signals if public_signals is None else public_signals,
        )

    def input_results(self, tx, previous):
        from tx_engine import Context, Script

        codes = managed_script_code(), self.sponsor_lock, self.companion_code
        results = []
        for vin, (parent, code) in enumerate(zip(previous, codes, strict=True)):
            digest = hash256(signing_preimage(tx, vin, parent, code, SIGHASH))
            context = Context(Script.parse(blob(tx.inputs[vin].script)),
                              lock_script=Script.parse(blob(parent.output.script)),
                              tx_version=tx.version, z=digest)
            results.append(context.evaluate(quiet=True))
        return tuple(results)


def _cases(fixture):
    active = fixture.token("alice")
    frozen = fixture.token("alice", frozen=True)
    seed = UTXO(fixture.funding("initial CR04 token", active), 0)
    freeze_previous = fixture.previous("freeze sponsor", seed, 0)
    freeze_candidate = fixture.prepare(freeze_previous, "freeze")
    freeze = fixture.assemble(freeze_candidate)
    unfreeze_previous = fixture.previous("unfreeze sponsor", UTXO(freeze, 0), 1)
    unfreeze_candidate = fixture.prepare(unfreeze_previous, "unfreeze")
    unfreeze = fixture.assemble(unfreeze_candidate)
    transfer_previous = fixture.previous("resumed transfer sponsor", UTXO(unfreeze, 0), 2)
    transfer_draft = fixture.draft(transfer_previous, fixture.token("bob"))
    transfer = fixture.native(transfer_draft, transfer_previous, "transfer", "alice")
    expected_outputs = (frozen, active, fixture.token("bob"))
    if tuple(tx.outputs[0] for tx in (freeze, unfreeze, transfer)) != expected_outputs:
        raise ValueError("CR04 lifecycle changed state, owner, or amount unexpectedly")
    try:
        fixture.assemble(unfreeze_candidate, public_signals=freeze_candidate.public_signals)
    except ValueError as error:
        if "proof" not in str(error).lower():
            raise
    else:
        raise ValueError("management assembler accepted proof public signals for a different candidate")

    cases = {
        "freeze": Case(freeze, freeze_previous, "freeze", "active_to_frozen"),
        "unfreeze": Case(unfreeze, unfreeze_previous, "unfreeze", "frozen_to_active"),
        "resumed-payment": Case(transfer, transfer_previous, "transfer", "authorized_holder_payment"),
    }

    def reject(label, draft, previous, *, action="freeze", signer="operator", check, positive="freeze"):
        tx = fixture.native(draft, previous, action, signer)
        cases[label] = Case(tx, previous, action, check, (0,), positive)

    reject("wrong-manager", freeze_candidate.tx, freeze_previous, signer="bob", check="manager_signature")
    reject("holder-only", freeze_candidate.tx, freeze_previous, signer="alice", check="manager_signature")
    reject("freeze-twice", fixture.draft(unfreeze_previous, frozen), unfreeze_previous,
           check="freeze_requires_active_input", positive="unfreeze")
    reject("unfreeze-active", fixture.draft(freeze_previous, active), freeze_previous,
           action="unfreeze", check="unfreeze_requires_frozen_input")
    reject("pay-while-frozen", fixture.draft(unfreeze_previous, fixture.token("bob")), unfreeze_previous,
           action="transfer", signer="alice", check="transfer_requires_active_input", positive="unfreeze")
    reject("changed-owner", fixture.draft(freeze_previous, fixture.token("bob", frozen=True)), freeze_previous,
           check="management_preserves_holder")
    change = freeze_candidate.tx.outputs[-1]
    inflated = replace(freeze_candidate.tx, outputs=(fixture.token("alice", frozen=True, sats=TOKEN_SATS + 1),
                                                    replace(change, value=change.value - 1)))
    reject("changed-amount", inflated, freeze_previous, check="management_preserves_colored_satoshis")
    foreign = fixture.token("alice", frozen=True, policy=fixture.foreign_policy)
    reject("changed-asset", fixture.draft(freeze_previous, foreign), freeze_previous, check="management_preserves_asset")
    extra = replace(freeze_candidate.tx, outputs=(frozen, fixture.token("bob", sats=1),
                                                 replace(change, value=change.value - 1)))
    reject("extra-token-output", extra, freeze_previous, check="management_requires_one_token_output_and_sponsor_change")

    # Keep the exact valid unfreeze candidate, changing only vin 2 to a stale proof witness.
    stale = unfreeze.with_script(2, freeze.inputs[2].script)
    cases["proof-candidate-mismatch"] = Case(stale, unfreeze_previous, "unfreeze",
                                             "companion_signature_binds_exact_candidate", (2,), "unfreeze")
    return cases


def replay_managed(node=None):
    """Return checked acceptance receipts and the exact raw transaction graph."""
    metadata = chain_metadata()
    if metadata["commit"] != CONTEXT_PIN:
        raise ValueError(f"expected pinned chain-gang {CONTEXT_PIN}")
    fixture = ManagedFixture()
    rows, raw = {}, {}
    for label, case in _cases(fixture).items():
        tx = case.tx
        parents = tuple(utxo.parent for utxo in case.previous)
        inputs = []
        roles = ("managed_token", "ordinary_sponsor", "signature_only_companion")
        for vin, (txin, utxo, role) in enumerate(zip(tx.inputs, case.previous, roles, strict=True)):
            if Outpoint(txin.txid, txin.vout) != utxo.outpoint:
                raise ValueError(f"{label}: direct parent does not match vin {vin}")
            inputs.append({"vin": vin, "role": role, "outpoint": utxo.outpoint.text(), "sats": utxo.output.value})
        outputs = []
        for vout, output in enumerate(tx.outputs):
            row = {"vout": vout, "outpoint": Outpoint(tx.txid_wire(), vout).text(), "sats": output.value}
            if output.script == fixture.sponsor_lock:
                row["role"] = "ordinary_change"
            else:
                foreign = label == "changed-asset" and vout == 0
                token = open_managed_token(output, fixture.foreign_policy if foreign else fixture.policy)
                if token is None:
                    raise ValueError(f"{label}: unrecognized fixture output at vout {vout}")
                row.update(role="foreign_managed_token" if foreign else "managed_token", frozen=token.frozen,
                           holder=token.owner_key.hex(), anchor=token.anchor.text())
            outputs.append(row)
        fee_sats = sum(item.output.value for item in case.previous) - sum(out.value for out in tx.outputs)
        if fee_sats != FEE_SATS:
            raise ValueError(f"{label}: control changed the configured fee")
        accepted = chain_verdict(tx, parents)
        vin_results = fixture.input_results(tx, case.previous)
        expected = tuple(vin not in case.failing_vins for vin in range(len(tx.inputs)))
        if accepted != all(expected) or vin_results != expected:
            raise ValueError(f"{label}: unexpected chain-gang full and per-vin verdicts {accepted}, {vin_results}")
        node_row = None
        if node is not None:
            observed = tuple(node.verdicts(tx, parents, timeout_us=1_000_000))
            if observed != expected:
                raise ValueError(f"{label}: Node Script replay differed from chain-gang: {observed}")
            node_row = {"mode": "verifyscript", "inputs": observed}
        rows[label] = {
            "action": case.action, "targeted_assertion": case.check, "txid": tx.txid(),
            "passing_control": case.passing_control, "blocked_vins": case.failing_vins,
            "inputs": inputs, "outputs": outputs, "fee_sats": fee_sats,
            "chain_gang": {"full_transaction_accepted": accepted, "inputs": vin_results}, "bsv_node": node_row,
        }
        for related in (tx, *parents):
            raw[related.txid()] = related.serialize().hex()
    return {
        "scope": "CR04 managed covenant with a synthetic initial token and deterministic test keys",
        "verifier_fixture": "ALL/ForkID signature-only input for the exact candidate",
        "sdk_rejected_stale_proof_public_signals": True,
        "groth16": "not_run", "zk_lineage": "not_run", "block_inclusion": "not_run", "spend_observation": "unknown",
        "chain_gang": metadata, "bsv_node_version": node.version if node else None,
        "token_script_sha256": sha256(managed_script_code()).hexdigest(), "cases": rows,
    }, raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transactions", type=Path, help="write the raw transaction graph as XZ JSON")
    parser.add_argument("--node", action="store_true", help="also verify each input on a peerless regtest node")
    args = parser.parse_args()
    try:
        node = None
        if args.node:
            node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
            if node.call("getconnectioncount", []) != 0:
                raise ValueError("Script replay requires a peerless regtest node")
        report, transactions = replay_managed(node)
        if args.transactions is not None:
            with lzma.open(args.transactions, "wt", encoding="utf-8") as destination:
                json.dump(transactions, destination, sort_keys=True)
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
