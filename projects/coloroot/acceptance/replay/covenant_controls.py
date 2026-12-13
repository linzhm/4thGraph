"""Reproduce CR03 holder covenant rejections with deterministic synthetic prevouts."""

import argparse
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path

from fourthgraph.benchmark.validation import Node, chain_verdict
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.native_payments import p2pkh_lock
from projects.coloroot.protocol.spend import UTXO, build_spend
from fourthgraph.bsv.transaction import Outpoint, Transaction, hash256

from contract import open_token_lock, script_code, token_signing_request, token_unlock
from test_batch_verifier import BatchVerifierTests


@dataclass(frozen=True)
class Control:
    tx: Transaction
    previous: tuple[UTXO, ...]
    passing_tx: Transaction
    passing_previous: tuple[UTXO, ...]
    assertion: str
    failing_vins: tuple[int, ...]
    details: dict


def _holder_with_opening(fixture, signed, draft, previous, *, partner=None, ordered=None):
    request = token_signing_request(draft, 0, previous, fixture.policy)
    points, other, sponsor, outputs, preimage = request.witness_data
    fields = (points, other if partner is None else partner, sponsor,
              outputs if ordered is None else ordered, preimage)
    signature = fixture.keys.sign(replace(request, authorizer="alice"))
    return signed.with_script(0, token_unlock(replace(request, witness_data=fields), signature))


def _controls(fixture):
    left = UTXO(fixture.funding(fixture.token(4_000, "alice")), 0)
    draft, single = fixture.unsigned((left,), (fixture.token(4_000, "bob"),), 0)
    full = fixture.seal(draft, single, ("alice",))
    change = draft.outputs[-1]
    wrong_holder = fixture.seal(draft, single, ("bob",))
    inflated = replace(draft, outputs=(fixture.token(4_001, "bob"), replace(change, value=change.value - 1)))
    inflated = fixture.seal(inflated, single, ("alice",))
    redirected = replace(draft, outputs=(draft.outputs[0], replace(change, script=p2pkh_lock(b"r" * 20))))
    redirected = fixture.seal(redirected, single, ("alice",))

    split = replace(draft, outputs=(fixture.token(3_999, "bob"), fixture.token(1, "review"), change))
    valid_split = fixture.seal(split, single, ("alice",))
    old_outputs = b"".join(output.serialize() for output in draft.outputs)
    extra = _holder_with_opening(fixture, valid_split, split, single, ordered=old_outputs)

    right = UTXO(fixture.funding(fixture.token(6_000, "bob")), 0)
    merge_draft, merge_previous = fixture.unsigned((left, right), (fixture.token(10_000, "review"),), 1)
    merge = fixture.seal(merge_draft, merge_previous, ("alice", "bob"))
    other = UTXO(fixture.funding(right.output), 0)
    substituted = _holder_with_opening(fixture, merge, merge_draft, merge_previous, partner=other.parent.serialize())

    foreign_policy = replace(fixture.policy, anchor=Outpoint(b"f" * 32, 0))
    foreign = UTXO(fixture.funding(fixture.token(6_000, "bob", foreign_policy)), 0)
    # The replacements have the same amount, owner, and compiled lock template.
    # The issuer outpoint is the only difference in their locking scripts.
    def without_anchor(output):
        return output.script[:5] + output.script[41:]

    if (right.output.value != foreign.output.value or without_anchor(right.output) != without_anchor(foreign.output)
            or right.output.script == foreign.output.script):
        raise ValueError("foreign issuance control changed fields besides the issuance anchor")
    foreign_previous = (left, foreign, *merge_previous[2:])
    foreign_draft = build_spend(foreign_previous, merge_draft.outputs)
    foreign_merge = fixture.seal(foreign_draft, foreign_previous, ("alice", "bob"), unchecked=True)

    controls = {
        "wrong-holder": Control(wrong_holder, single, full, single, "holder_signature", (0,), {
            "authorized_holder_key": fixture.keys.public["alice"].hex(),
            "signing_key_used": fixture.keys.public["bob"].hex(),
        }),
        "foreign-issuance": Control(foreign_merge, foreign_previous, merge, merge_previous,
                                    "same_issuance_anchor", (0, 1), {
            "recognized_anchor": fixture.policy.anchor.text(), "other_anchor": foreign_policy.anchor.text(),
            "comparable_local_outpoint": right.outpoint.text(), "substituted_foreign_outpoint": foreign.outpoint.text(),
            "same_template_amount_and_holder": True,
        }),
        "substituted-prevout-opening": Control(substituted, merge_previous, merge, merge_previous,
                                               "opened_parent_matches_actual_input_outpoint", (0,), {
            "inspecting_vin": 0, "actual_parent_vin": 1, "actual_parent_outpoint": right.outpoint.text(),
            "substituted_opening_outpoint": other.outpoint.text(), "opened_txout_identical": True,
        }),
        "inflation-plus-one": Control(inflated, single, full, single, "conserve_colored_satoshis", (0,), {
            "input_colored_sats": 4_000, "output_colored_sats": 4_001,
        }),
        "extra-token-output-after-full-payment": Control(extra, single, valid_split, single,
                                                         "exact_ordered_outputs", (0,), {
            "original_full_payment_outpoint": Outpoint(full.txid_wire(), 0).text(),
            "added_token_outpoint": Outpoint(extra.txid_wire(), 1).text(),
            "colored_total_conserved": True, "uses_stale_ordered_output_opening": True,
            "old_ordered_outputs_sha256d": hash256(old_outputs).hex(),
            "actual_ordered_outputs_sha256d": hash256(b"".join(output.serialize() for output in extra.outputs)).hex(),
        }),
        "redirected-ordinary-change": Control(redirected, single, full, single, "change_matches_sponsor_lock", (0,), {
            "redirected_vout": 1, "expected_lock": fixture.sponsor_lock.hex(),
            "substituted_lock": redirected.outputs[1].script.hex(),
        }),
    }
    extra_transactions = (other.parent, full)
    return controls, extra_transactions


def _inputs(tx, previous):
    found = []
    for vin, (txin, parent) in enumerate(zip(tx.inputs, previous, strict=True)):
        point = Outpoint(txin.txid, txin.vout)
        if point != parent.outpoint:
            raise ValueError(f"vin {vin} does not match its actual previous output")
        role = {len(previous) - 2: "ordinary_sponsor", len(previous) - 1: "synthetic_verifier"}.get(vin, "colored")
        found.append({"vin": vin, "outpoint": point.text(), "role": role, "sats": parent.output.value})
    return found


def replay_controls(node=None):
    metadata = chain_metadata()
    if metadata["commit"] != CONTEXT_PIN:
        raise ValueError(f"expected pinned chain-gang {CONTEXT_PIN}")
    fixture = BatchVerifierTests()
    fixture.setUp()
    controls, extras = _controls(fixture)
    raw = {tx.txid(): tx.serialize().hex() for tx in extras}
    cases = {}
    for label, control in controls.items():
        tx, previous = control.tx, control.previous
        good, good_previous = control.passing_tx, control.passing_previous
        inputs = _inputs(tx, previous)
        _inputs(good, good_previous)
        parents = tuple(utxo.parent for utxo in previous)
        good_parents = tuple(utxo.parent for utxo in good_previous)
        full = chain_verdict(tx, parents)
        full_good = chain_verdict(good, good_parents)
        vin_results = fixture.batch_input_results(tx, previous)
        good_vins = fixture.batch_input_results(good, good_previous)
        failures = tuple(vin for vin, accepted in enumerate(vin_results) if not accepted)
        if full or not full_good or failures != control.failing_vins or not all(good_vins):
            raise ValueError(f"{label}: native Script verdict mismatch, negative {vin_results}, passing control {good_vins}")
        node_row = None
        if node is not None:
            verified = node.verdicts(tx, parents, timeout_us=1_000_000)
            verified_good = node.verdicts(good, good_parents, timeout_us=1_000_000)
            if tuple(verified) != vin_results or tuple(verified_good) != good_vins:
                raise ValueError(f"{label}: Node Script replay differed from chain-gang")
            node_row = {"mode": "verifyscript", "inputs": verified, "passing_control_inputs": verified_good}
        txid = tx.txid_wire()
        outputs = [{"vout": vout, "outpoint": Outpoint(txid, vout).text(), "sats": output.value,
                    "role": "colored" if open_token_lock(fixture.policy, output) is not None else "ordinary_change"}
                   for vout, output in enumerate(tx.outputs)]
        cases[label] = {
            "targeted_assertion": control.assertion, "execution_layer": "CR03_holder_locking_script",
            "blocked_vins": failures, "txid": tx.txid(), "inputs": inputs, "outputs": outputs,
            "fee_sats": sum(parent.output.value for parent in previous) - sum(output.value for output in tx.outputs),
            "chain_gang": {"full_transaction_accepted": full, "inputs": vin_results},
            "passing_control": {"txid": good.txid(), "full_transaction_accepted": full_good, "inputs": good_vins},
            "bsv_node": node_row, "mutation": control.details,
        }
        for related in (tx, good, *parents, *good_parents):
            raw[related.txid()] = related.serialize().hex()
    return {
        "scope": "synthetic CR03 covenant fixtures and test-only keys",
        "verifier_fixture": "ALL/ForkID signature-only lock", "groth16": "not_run",
        "chain_gang": metadata, "bsv_node_version": node.version if node else None,
        "token_script_sha256": sha256(script_code(batched=True)).hexdigest(),
        "block_inclusion": "not_run", "zk_lineage": "not_run", "spend_observation": "unknown",
        "cases": cases,
    }, raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transactions", type=Path, help="write the fixture raw transaction map as XZ JSON")
    parser.add_argument("--node", action="store_true", help="also run per-vin verifyscript on a peerless regtest node")
    args = parser.parse_args()
    try:
        node = None
        if args.node:
            node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
            if node.call("getconnectioncount", []) != 0:
                raise ValueError("Script replay requires a peerless regtest node")
        report, transactions = replay_controls(node)
        if args.transactions is not None:
            with lzma.open(args.transactions, "xt", encoding="utf-8") as destination:
                json.dump(transactions, destination, sort_keys=True)
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
