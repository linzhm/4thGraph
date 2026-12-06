"""Replay shared CR06 merge witnesses with deterministic test-only keys."""

import argparse
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path

from fourthgraph.benchmark.validation import Node
from fourthgraph.bsv.script import asm, push, script_operations
from fourthgraph.bsv.spend import UTXO, build_spend, signing_preimage
from fourthgraph.bsv.transaction import Outpoint, Output, Transaction, blob, hash256
from fourthgraph.compiler.api import BuildRequest, build
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.source import evaluate

from managed_fresh_controls import FORTH, FREEZE, SIGHASH, TRANSFER, UNFREEZE, Fixture


@dataclass(frozen=True)
class HolderWitness:
    points: bytes
    sibling_parent: bytes
    sponsor_parent: bytes
    verifier_parent: bytes
    ordered_outputs: bytes
    action: bytes
    preimage: bytes
    signature: bytes

    def fields(self):
        return (self.points, self.sibling_parent, self.sponsor_parent, self.verifier_parent,
                self.ordered_outputs, self.action, self.preimage, self.signature)


@dataclass(frozen=True)
class SignedSettlement:
    transaction: Transaction
    previous: tuple[UTXO, ...]
    holder_witnesses: tuple[HolderWitness, ...]
    proof: object = None


class SharedFixture(Fixture):
    """CR06 variant of the CR05 fresh-verifier replay fixture."""

    def __init__(self, node=None, proof_build=None):
        super().__init__(node, proof_build)
        source = FORTH / "settlement-managed-shared.fth"
        artifact = build(BuildRequest(source, entry="settle", options={"optimize": "safe"}))["artifact"]
        self.constructor = ScriptBuilder.from_file(FORTH / "managed-shared-constructor.fth")
        self.code = self.constructor.emit("cr06-settlement-code", bytes.fromhex(artifact["script_hex"]))
        self.identity = self.make_identity(*self.identity_fields())
        self.transactions = {}

    def identity_fields(self):
        """Return anchor, rule, verifier commitment and manager in wire order."""
        return self.identity[3:39], self.identity[39:71], self.identity[71:103], self.identity[103:136]

    def make_identity(self, anchor, rule, verifier_commitment, manager):
        identity, = evaluate(self.constructor.words["cr06-identity"], anchor, rule, verifier_commitment, manager)
        return identity

    def coin(self, sats, holder, *, frozen=False, identity=None):
        identity = self.identity if identity is None else identity
        owner = self.keys.public[holder]
        status = bytes((int(frozen),))
        lock = self.constructor.emit("cr06-token-lock", identity, owner, status, self.code)
        output = Output(sats, lock)
        wire, = evaluate(self.constructor.words["cr06-token-output"], sats, identity, owner, status, self.code)
        if wire != output.serialize():
            raise ValueError("Forth did not serialize the exact TxOut")
        return output

    def input_results(self, tx, previous):
        from tx_engine import Context, Script

        codes = (self.code,) * (len(previous) - 2) + (self.sponsor_lock, self.verifier_code)
        results = []
        for vin, (parent, code) in enumerate(zip(previous, codes, strict=True)):
            digest = hash256(signing_preimage(tx, vin, parent, code, SIGHASH))
            context = Context(Script.parse(blob(tx.inputs[vin].script)),
                              lock_script=Script.parse(blob(parent.output.script)),
                              tx_version=tx.version, z=digest)
            results.append(context.evaluate(quiet=True))
        return tuple(results)

    def check(self, tx, previous, expected):
        for vin, (txin, coin) in enumerate(zip(tx.inputs, previous, strict=True)):
            if Outpoint(txin.txid, txin.vout) != coin.outpoint:
                raise ValueError(f"vin {vin} does not match its supplied previous output")
        result = super().check(tx, previous, expected)
        if len(previous) in (3, 4):
            observed = self.input_results(tx, previous)
            if observed != expected:
                raise ValueError(f"{tx.txid()}: unexpected chain-gang per-vin verdicts {observed}, expected {expected}")
            result["chain_gang_inputs"] = observed
        for related in (tx, *(coin.parent for coin in previous)):
            self.transactions[related.txid()] = related.serialize().hex()
        return result

    def assemble(self, label, draft, previous, holders, *, action=TRANSFER):
        """Sign the actual ordered body and build each of its CR06 input witnesses."""
        tokens, sponsor, companion = previous[:-2], previous[-2], previous[-1]
        points = b"".join(txin.outpoint() for txin in draft.inputs)
        ordered = b"".join(output.serialize() for output in draft.outputs)
        full_verifier_parent = companion.parent.serialize()
        final = draft
        witnesses = []
        for vin, (token, holder) in enumerate(zip(tokens, holders, strict=True)):
            fields = HolderWitness(
                points=points,
                sibling_parent=tokens[1 - vin].parent.serialize() if len(tokens) == 2 else b"",
                sponsor_parent=sponsor.parent.serialize(),
                verifier_parent=full_verifier_parent if vin == 0 else b"",
                ordered_outputs=ordered, action=action,
                preimage=signing_preimage(draft, vin, token, self.code, SIGHASH),
                signature=self.signature(draft, vin, token, holder, self.code),
            )
            witnesses.append(fields)
            final = self.with_holder_witness(final, vin, fields)
        sponsor_vin = len(tokens)
        final = final.with_script(sponsor_vin, self.fee_witness(draft, sponsor_vin, sponsor))
        verifier_vin = sponsor_vin + 1
        view = signing_preimage(draft, verifier_vin, companion, self.verifier_code, SIGHASH)
        signature = self.signature(draft, verifier_vin, companion, self.verifier_role, self.verifier_code)
        proof = None
        if self.proof_build is None:
            packet = push(b"CR06 signature-only fixture")
        else:
            proof = self.proof_build.prove(draft, companion, label=label)
            if proof.preimage != view:
                raise ValueError("proof view differs from the actual verifier signing request")
            packet = proof.packet
        final = final.with_script(verifier_vin, push(signature + bytes([SIGHASH])) + push(view) + packet)
        return SignedSettlement(final, previous, tuple(witnesses), proof)

    def with_holder_witness(self, tx, vin, witness):
        script = self.constructor.emit("cr06-holder-unlock", *witness.fields())
        return tx.with_script(vin, script)

    def record(self, label, signed, expected, *, check=None, passing_control=None):
        tx, previous = signed.transaction, signed.previous
        verdict = self.check(tx, previous, expected)
        openings = tuple(witness.verifier_parent for witness in signed.holder_witnesses)
        for vin, opening in enumerate(openings):
            pushes = tuple(script_operations(tx.inputs[vin].script))
            if len(pushes) != 8 or pushes[3] != push(opening):
                raise ValueError(f"{label}: vin {vin} verifier parent differs from its canonical push")
        roles = ("colored",) * len(openings) + ("ordinary_sponsor", "verifier")
        row = {
            "txid": tx.txid(),
            "inputs": [{"vin": vin, "outpoint": coin.outpoint.text(), "sats": coin.output.value, "role": role}
                       for vin, (coin, role) in enumerate(zip(previous, roles, strict=True))],
            "outputs": [{"vout": index, "outpoint": Outpoint(tx.txid_wire(), index).text(),
                         "sats": output.value, "role": "ordinary_change" if index == len(tx.outputs) - 1 else "colored"}
                        for index, output in enumerate(tx.outputs)],
            "verifier": previous[-1].outpoint.text(),
            "wire_bytes": len(tx.serialize()),
            "fee_sats": sum(coin.output.value for coin in previous) - sum(output.value for output in tx.outputs),
            "holder_unlock_bytes": tuple(len(txin.script) for txin in tx.inputs[:len(openings)]),
            "direct_verifier_parent_bytes": len(previous[-1].parent.serialize()),
            "direct_verifier_parent_push_bytes": sum(len(push(parent)) for parent in openings),
            "opened_verifier_parent_bytes_per_holder": tuple(map(len, openings)),
            "blocked_vins": tuple(vin for vin, accepted in enumerate(expected) if not accepted),
            **verdict,
        }
        if check is not None:
            row.update(targeted_assertion=check, passing_control=passing_control)
        if signed.proof is not None:
            row.update(proof_sha256=signed.proof.proof_sha256, proof_packet_bytes=len(signed.proof.packet),
                       snarkjs_verified=True, proof_public_signals=signed.proof.public_signals)
            actual = {"transaction_hex": tx.serialize().hex(),
                      "previous_transactions": [coin.parent.serialize().hex() for coin in previous], **row}
            (self.proof_build.output / "settlement.json").write_text(json.dumps(actual, indent=2) + "\n")
        self.cases[label] = row
        return tx

    def prepare(self, label, tokens, outputs, companion):
        sponsor = self.funding(f"sponsor-{label}", Output(50_000, self.sponsor_lock))
        previous = (*tokens, sponsor, companion)
        return build_spend(previous, (*outputs, Output(49_000, self.sponsor_lock))), previous

    def spend(self, label, tokens, holders, outputs, companion, *, action=TRANSFER):
        draft, previous = self.prepare(label, tokens, outputs, companion)
        signed = self.assemble(label, draft, previous, holders, action=action)
        return self.record(label, signed, (True,) * len(previous))


def _positive_cases(fixture):
    def spend(label, tokens, holders, outputs, *, action=TRANSFER, verifier_vout=0):
        companion = fixture.companion(label, index=verifier_vout)
        return fixture.spend(label, tokens, holders, outputs, companion, action=action)

    coin = fixture.coin
    initial = fixture.funding("initial-token", coin(10_000, "alice"))
    frozen = spend("freeze", (initial,), ("operator",), (coin(10_000, "alice", frozen=True),), action=FREEZE)
    thawed = spend("unfreeze", (UTXO(frozen, 0),), ("operator",), (coin(10_000, "alice"),), action=UNFREEZE)
    paid = spend("payment", (UTXO(thawed, 0),), ("alice",), (coin(10_000, "bob"),), verifier_vout=1)
    split = spend("split", (UTXO(paid, 0),), ("bob",), (coin(4_000, "alice"), coin(6_000, "bob")))
    left = UTXO(spend("left-parent", (UTXO(split, 0),), ("alice",), (coin(4_000, "alice"),)), 0)
    right = UTXO(spend("right-parent", (UTXO(split, 1),), ("bob",), (coin(6_000, "bob"),)), 0)
    merged = spend("different-owner-merge", (left, right), ("alice", "bob"), (coin(10_000, "alice"),))
    same_split = spend("same-owner-split", (UTXO(merged, 0),), ("alice",),
                       (coin(4_000, "alice"), coin(6_000, "alice")))
    same_right = UTXO(spend("same-owner-right-parent", (UTXO(same_split, 1),), ("alice",),
                           (coin(6_000, "alice"),)), 0)
    spend("same-owner-merge", (UTXO(same_split, 0), same_right), ("alice", "alice"), (coin(10_000, "bob"),))
    return initial, UTXO(frozen, 0), left, right


def _negative_cases(fixture, initial, frozen, left, right):
    coin = fixture.coin
    holders = ("alice", "bob")
    verifier = fixture.companion("controls", index=1)
    draft, previous = fixture.prepare("controls", (left, right), (coin(10_000, "alice"),), verifier)
    good = fixture.assemble("control-merge", draft, previous, holders)
    fixture.record("control-merge", good, (True, True, True, True))

    def control(label, signed, blocked, assertion, *, passing="control-merge", overrides=None):
        if overrides:
            tx = signed.transaction
            witnesses = list(signed.holder_witnesses)
            for vin, fields in overrides.items():
                witnesses[vin] = replace(witnesses[vin], **fields)
                tx = fixture.with_holder_witness(tx, vin, witnesses[vin])
            signed = replace(signed, transaction=tx, holder_witnesses=tuple(witnesses))
        verdict = tuple(vin not in blocked for vin in range(len(signed.previous)))
        fixture.record(label, signed, verdict, check=assertion, passing_control=passing)

    verifier_raw = verifier.parent.serialize()
    control("missing-vin0-verifier", good, (0,), "vin0 opens the actual verifier parent",
            overrides={0: {"verifier_parent": b""}})
    control("unexpected-vin1-verifier", good, (1,), "actual vin1 uses a canonical empty verifier field",
            overrides={1: {"verifier_parent": verifier_raw}})
    control("swapped-opening-vins", good, (0, 1), "verifier opening follows the actual ordered token inputs",
            overrides={0: {"verifier_parent": b""}, 1: {"verifier_parent": verifier_raw}})
    wrong_verifier = fixture.companion("substitute", index=1)
    if wrong_verifier.output != verifier.output or wrong_verifier.outpoint == verifier.outpoint:
        raise ValueError("wrong verifier control did not isolate the parent outpoint")
    control("wrong-verifier-outpoint", good, (0,), "verifier parent hash matches the actual verifier outpoint",
            overrides={0: {"verifier_parent": wrong_verifier.parent.serialize()}})
    foreign_lock = asm("OP_2DROP OP_NOP OP_CODESEPARATOR") + fixture.verifier_code
    foreign_verifier = fixture.companion("foreign-lock", verifier_lock=foreign_lock)
    foreign_previous = (*previous[:-1], foreign_verifier)
    foreign_draft = build_spend(foreign_previous, draft.outputs)
    foreign_signed = fixture.assemble("foreign-verifier-lock", foreign_draft, foreign_previous, holders)
    control("foreign-verifier-lock", foreign_signed, (0,), "the opened zero-sat verifier lock matches the committed hash")
    verifier_as_sponsor = b"".join(txin.outpoint() for txin in (*draft.inputs[:2], *reversed(draft.inputs[2:])))
    control("wrong-vin-vector", good, (1,), "vin1 still binds the full ordered input vector",
            overrides={1: {"points": verifier_as_sponsor}})

    lookalike = fixture.funding("lookalike-sibling", left.output)
    control("unauthenticated-vin0-sibling", good, (1,), "vin1 authenticates the exact vin0 outpoint and its covenant",
            overrides={1: {"sibling_parent": lookalike.parent.serialize()}})
    wrong0 = fixture.assemble("wrong-vin0-holder", draft, previous, ("bob", "bob"))
    control("invalid-vin0-with-passing-vin1", wrong0, (0,), "vin0 holder must authorize the actual merge")
    wrong1 = fixture.assemble("wrong-vin1-holder", draft, previous, ("alice", "alice"))
    control("wrong-vin1-holder", wrong1, (1,), "vin1 holder must authorize the actual merge")

    def substitute(label, replacement, assertion):
        changed_previous = (replacement, *previous[1:])
        changed_draft = build_spend(changed_previous, draft.outputs)
        signed = fixture.assemble(label, changed_draft, changed_previous, holders)
        control(label, signed, (0, 1), assertion)

    anchor, rule, commitment, manager = fixture.identity_fields()
    foreign_anchor = bytes((anchor[0] ^ 1,)) + anchor[1:]
    foreign = fixture.make_identity(foreign_anchor, rule, commitment, manager)
    substitute("cross-anchor-merge", fixture.funding("foreign-anchor", coin(4_000, "alice", identity=foreign)),
               "vin1 only delegates to an active covenant of the same issuance anchor")
    other_manager = fixture.make_identity(anchor, rule, commitment, fixture.keys.public["review"])
    substitute("cross-manager-account-merge", fixture.funding("foreign-manager", coin(4_000, "alice", identity=other_manager)),
               "both token inputs agree on the immutable manager account")
    substitute("frozen-vin0-merge", fixture.funding("frozen-sibling", coin(4_000, "alice", frozen=True)),
               "vin1 still opens and enforces the active status of vin0")

    reversed_previous = (right, left, *previous[2:])
    reversed_draft = build_spend(reversed_previous, draft.outputs)
    reversed_merge = fixture.assemble("reversed-merge", reversed_draft, reversed_previous, tuple(reversed(holders)))
    fixture.record("reversed-merge", reversed_merge, (True, True, True, True))
    control("stale-role-after-input-reorder", reversed_merge, (0, 1),
            "moving the token inputs requires the verifier opening to move to the new actual vin0",
            passing="reversed-merge", overrides={0: {"verifier_parent": b""}, 1: {"verifier_parent": verifier_raw}})

    paid_to_bob_draft = replace(draft, outputs=(coin(10_000, "bob"), draft.outputs[-1]))
    paid_to_bob = fixture.assemble("changed-candidate", paid_to_bob_draft, previous, holders)
    fixture.record("changed-candidate", paid_to_bob, (True, True, True, True))
    control("stale-output-opening", paid_to_bob, (1,), "vin1 binds the complete current ordered outputs",
            passing="changed-candidate", overrides={1: {"ordered_outputs": good.holder_witnesses[1].ordered_outputs}})
    control("stale-signed-candidate", paid_to_bob, (1,), "a vin1 signature from an earlier output candidate cannot be reused",
            passing="changed-candidate", overrides={1: {"signature": good.holder_witnesses[1].signature}})

    smaller = fixture.funding("smaller-right-parent", coin(5_999, "bob"))
    smaller_previous = (left, smaller, *previous[2:])
    smaller_draft = build_spend(smaller_previous, (coin(9_999, "alice"), draft.outputs[-1]))
    good_amount = fixture.assemble("conserve-9999-sats", smaller_draft, smaller_previous, holders)
    fixture.record("conserve-9999-sats", good_amount, (True, True, True, True))
    inflated = replace(smaller_draft, outputs=(coin(10_000, "alice"), replace(draft.outputs[-1], value=48_999)))
    signed_inflated = fixture.assemble("inflate-one-sat", inflated, smaller_previous, holders)
    control("inflate-one-sat", signed_inflated, (0, 1), "ordinary sponsor sats cannot inflate colored outputs",
            passing="conserve-9999-sats")
    extra = replace(draft, outputs=(coin(4_000, "alice"), coin(6_000, "bob"), draft.outputs[-1]))
    signed_extra = fixture.assemble("extra-merge-output", extra, previous, holders)
    control("extra-merge-output", signed_extra, (0, 1), "merge has one colored output even when amounts conserve")
    repeated_previous = (left, left, *previous[2:])
    repeated_draft = build_spend(repeated_previous, (coin(8_000, "alice"), draft.outputs[-1]))
    repeated = fixture.assemble("duplicate-token-outpoint", repeated_draft, repeated_previous, ("alice", "alice"))
    control("duplicate-token-outpoint", repeated, (0, 1), "the ordered input vector cannot repeat an outpoint")

    for operation, token, status, action in (
        ("freeze", initial, True, FREEZE),
        ("unfreeze", frozen, False, UNFREEZE),
    ):
        good_label = f"{operation}-control"
        manage_draft, manage_previous = fixture.prepare(good_label, (token,), (coin(10_000, "alice", frozen=status),), verifier)
        manage = fixture.assemble(good_label, manage_draft, manage_previous, ("operator",), action=action)
        fixture.record(good_label, manage, (True, True, True))
        control(f"missing-{operation}-verifier", manage, (0,), "management always requires an exact verifier opening", passing=good_label,
                overrides={0: {"verifier_parent": b""}})
    pay_draft, pay_previous = fixture.prepare("payment-control", (initial,), (coin(10_000, "bob"),), verifier)
    pay = fixture.assemble("payment-control", pay_draft, pay_previous, ("alice",))
    fixture.record("payment-control", pay, (True, True, True))
    control("single-without-verifier", pay, (0,), "a one-token transfer always opens the verifier", passing="payment-control",
            overrides={0: {"verifier_parent": b""}})


def replay(node=None):
    fixture = SharedFixture(node)
    _negative_cases(fixture, *_positive_cases(fixture))
    report = {
        "scope": "CR06 synthetic funding and signature-only verifier, using actual signed Script witnesses",
        "script_code_bytes": len(fixture.code),
        "script_code_sha256": sha256(fixture.code).hexdigest(),
        "chain_gang": fixture.chain_gang,
        "bsv_node_version": node.version if node else None,
        "node_mode": "verifyscript" if node else None,
        "block_inclusion": "not_run",
        "groth16": "not_run",
        "spend_observation": "unknown",
        "preparations": fixture.preparations,
        "cases": fixture.cases,
    }
    return report, fixture.transactions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", action="store_true", help="also replay every input on a peerless BSV regtest node")
    parser.add_argument("--report", type=Path, help="write the JSON report to this path")
    parser.add_argument("--transactions", type=Path, help="write the raw transaction map as XZ JSON")
    args = parser.parse_args()
    try:
        node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if args.node else None
        if node is not None and node.call("getconnectioncount", []) != 0:
            raise ValueError("Script replay requires a peerless regtest node")
        report, transactions = replay(node)
        if args.transactions is not None:
            with lzma.open(args.transactions, "wt", encoding="utf-8") as destination:
                json.dump(transactions, destination, sort_keys=True)
        receipt = json.dumps(report, indent=2, sort_keys=True) + "\n"
        if args.report is None:
            print(receipt, end="")
        else:
            args.report.write_text(receipt, encoding="utf-8")
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
