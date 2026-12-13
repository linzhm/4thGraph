"""Replay the CR04 Foundry lifecycle with six test Groth16 settlement companions."""

import argparse
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from hashlib import file_digest, new, sha256
import json
import lzma
import os
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from ecdsa.util import sigencode_der_canonize

from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata, chain_verdict
from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.script import asm, push, script_operations
from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Outpoint, Output, Transaction
from fourthgraph.replay.workflow import TestKeys

from projects.coloroot.contract.foundry_management import management_adapter, management_pin
from projects.coloroot.protocol.managed import ManagedSettlementPolicy, managed_script_code
from projects.coloroot.protocol.token import BATCH_SLOTS, SIGHASH, SUPPLY, proof_field_hash
from foundry_management_case import ANCHOR_TX, RULE, SCRIPT_SHA256, funding
from prover import Build, LINKER_REVISION, ProofMaterial, ProofTools, SPV_REVISION, _check_checkout, setup


STAGES = ("issue", "split", "left", "right", "merge", "freeze", "unfreeze")
DEFAULT_FEE_SATS = 1_000
ROOT_CIRCUIT = "colorroot_spend_view"


@dataclass(frozen=True)
class LifecycleResult:
    policy: ManagedSettlementPolicy
    transactions: dict[str, Transaction]
    previous: dict[str, tuple[UTXO, ...]]
    proofs: dict[str, ProofMaterial]
    raw: dict[str, str]
    report: dict


def load_build(output: Path, tools: ProofTools) -> Build:
    """Reopen the retained test setup after checking its recorded artifact hashes."""
    output = output.resolve()
    _check_checkout(tools.spv_checkout, SPV_REVISION)
    _check_checkout(tools.linker_checkout, LINKER_REVISION)
    receipt = json.loads((output / "build.json").read_bytes())
    checks = {
        "verifier.script": receipt["verifier_sha256"],
        f"{ROOT_CIRCUIT}.TEST-ONLY.vk.json": receipt["parameters"]["vk_sha256"],
        f"{ROOT_CIRCUIT}.TEST-ONLY.zkey": receipt["parameters"]["zkey_sha256"],
        f"{ROOT_CIRCUIT}.r1cs": receipt["circuit"]["r1cs_sha256"],
    }
    for name, expected in checks.items():
        with (output / name).open("rb") as source:
            if file_digest(source, "sha256").hexdigest() != expected:
                raise ValueError(f"retained proof build differs from its setup receipt: {name}")
    lock = (output / "verifier.script").read_bytes()
    separator = asm("OP_CODESEPARATOR")
    offset = 0
    start = None
    for operation in script_operations(lock):
        offset += len(operation)
        if operation == separator:
            start = offset
    if start is None:
        raise ValueError("retained verifier is missing its compact signing suffix")
    if receipt["parameters"]["approval"] != "test-only":
        raise ValueError("expected a test-only proof setup")
    return Build(output, tools, bytes.fromhex(receipt["policy_digest"]), receipt["companion_sats"],
                 lock, lock[start:], proof_field_hash(lock))


def _selected(coin):
    return {"transaction": coin.parent.serialize().hex(), "vout": coin.vout}


def _selected_outputs(tx, count):
    return tuple(UTXO(tx, vout) for vout in range(count))


def _p2pkh(key):
    return p2pkh_lock(new("ripemd160", sha256(key).digest()).digest())


def fixture_funding(build: Build):
    """Build deterministic offline funding fixtures for a full replay without a chain."""
    keys = TestKeys()
    anchor = UTXO(Transaction.parse(ANCHOR_TX), 0)
    batch = funding("cr04-lifecycle-verifiers", *(Output(0, build.verifier_lock) for _ in range(BATCH_SLOTS)))
    sponsor_lock = _p2pkh(keys.public["operator"])
    sponsors = {stage: UTXO(funding(f"cr04-lifecycle-{stage}-fee", Output(30_000, sponsor_lock)), 0)
                for stage in STAGES}
    return anchor, batch, sponsors


def replay_lifecycle(build: Build, *, anchor: UTXO, batch: Transaction, sponsors: Mapping[str, UTXO],
                     fee_sats: int = DEFAULT_FEE_SATS, node: Node | None = None,
                     submit: Callable[[str, Transaction, tuple[UTXO, ...]], None] | None = None) -> LifecycleResult:
    """Prepare and assemble every stage through one approved Foundry adapter."""
    metadata = chain_metadata()
    if metadata["commit"] != CONTEXT_PIN or sha256(managed_script_code()).hexdigest() != SCRIPT_SHA256:
        raise ValueError("expected the pinned replay engine and compiled CR04 covenant")
    keys = TestKeys()
    if (build.policy_digest != RULE or build.companion_sats != 0
            or build.verifier_field_hash != proof_field_hash(build.verifier_lock)
            or not build.script_code.startswith(push(keys.public["settle"]) + asm("OP_CHECKSIGVERIFY"))):
        raise ValueError("proof build differs from the approved CR04 lifecycle setup")
    if (batch.outputs[:BATCH_SLOTS] != (Output(0, build.verifier_lock),) * BATCH_SLOTS
            or any(output.script == build.verifier_lock for output in batch.outputs[BATCH_SLOTS:])):
        raise ValueError("expected exactly six zero-satoshi verifier outputs, then ordinary change if present")
    if set(sponsors) != set(STAGES) or len({coin.outpoint for coin in sponsors.values()}) != len(STAGES):
        raise ValueError("expected a distinct ordinary sponsor outpoint at every lifecycle stage")
    if type(fee_sats) is not int or fee_sats <= 0:
        raise ValueError("expected a positive ordinary sponsor fee")
    if anchor.output.value < SUPPLY or anchor.output.script != _p2pkh(keys.public["alice"]):
        raise ValueError("issuance anchor differs from the fixed amount and test issuer key")
    sponsor_lock = _p2pkh(keys.public["operator"])
    if any(coin.outpoint == anchor.outpoint or coin.output.script != sponsor_lock or coin.output.value < fee_sats
           for coin in sponsors.values()):
        raise ValueError("every stage needs its own ordinary funding output under the test sponsor key")

    policy = ManagedSettlementPolicy(anchor.outpoint, RULE, batch.txid_wire(), keys.public["review"],
                                     build.verifier_field_hash)
    approval = management_pin(policy)
    adapter = management_adapter(policy, approved=approval)
    transactions, previous, proofs, raw, rows = {}, {}, {}, {}, {}
    consumed = []
    run_id = uuid4().hex

    def recognize(coin, *, key, sats, frozen):
        result = adapter.dispatch("recognize", "validate", {
            "transaction": coin.parent.serialize(), "outpoint": coin.outpoint.text(),
        })
        actual = dict(result.original)
        expected = {"status": "Match", "outpoint": coin.outpoint.text(), "frozen": frozen,
                    "units": sats, "carrier_sats": sats, "holder": keys.public[key].hex(),
                    "issuance_anchor": anchor.outpoint.text(), "rule_sha256": RULE.hex()}
        if actual != expected:
            raise ValueError(f"Foundry recognized different state at {coin.outpoint.text()}")
        return {"vout": coin.vout, **actual}

    def record(label, tx, coins, roles, *, expected=None, **details):
        parents = tuple(coin.parent for coin in coins)
        points = tuple(Outpoint(item.txid, item.vout) for item in tx.inputs)
        if points != tuple(coin.outpoint for coin in coins):
            raise ValueError(f"{label}: serialized transaction selected different parent outpoints")
        expected = [True] * len(coins) if expected is None else expected
        engine_result = chain_verdict(tx, parents)
        node_result = node.verdicts(tx, parents, timeout_us=15_000_000) if node else None
        if engine_result != all(expected) or (node and node_result != expected):
            raise ValueError(f"{label}: complete-input replay differs: {engine_result}, {node_result}")
        fee = sum(coin.output.value for coin in coins) - sum(output.value for output in tx.outputs)
        if fee != fee_sats:
            raise ValueError(f"{label}: ordinary sponsor did not cover the exact fee")
        for item in (tx, *parents):
            raw[item.txid()] = item.serialize().hex()
        rows[label] = {
            "txid": tx.txid(), "tx_bytes": len(tx.serialize()), "fee_sats": fee,
            "inputs": [{"vin": vin, "role": role, "outpoint": coin.outpoint.text(), "sats": coin.output.value}
                       for vin, (role, coin) in enumerate(zip(roles, coins, strict=True))],
            "chain_gang_complete": engine_result, "node_verifyscript_inputs": node_result, **details,
        }

    def assemble(label, operation, req, coins, signers, tokens, *, companion=None):
        prepared = adapter.dispatch(operation, "prepare", req)
        body = Transaction.parse(bytes.fromhex(prepared["transaction"]))
        if prepared["candidate"] != sha256(body.serialize()).hexdigest():
            raise ValueError(f"{label}: candidate digest differs from the prepared wire transaction")
        signatures = {}
        for vin, (row, (role, key), coin) in enumerate(zip(prepared["signing"], signers, coins, strict=True)):
            if (row["vin"], row["role"], row["key"], row["sighash"], row["outpoint"], row["prevout"]) != (
                vin, role, keys.public[key].hex(), bytes((SIGHASH,)).hex(), coin.outpoint.text(),
                coin.output.serialize().hex(),
            ):
                raise ValueError(f"{label}: detached signing context differs at vin {vin}")
            signatures[role] = keys.keys[key].sign_digest_deterministic(
                bytes.fromhex(row["digest"]), hashfunc=sha256, sigencode=sigencode_der_canonize,
            ).hex()
        final_request = {**req, "candidate": prepared["candidate"], "signatures": signatures}
        details = {"operation": operation, "candidate": prepared["candidate"]}
        if companion is not None:
            started = perf_counter()
            proof = build.prove(body, companion, label=f"cr04-lifecycle-{run_id}-{label}")
            details["prover_seconds"] = perf_counter() - started
            proving = prepared["proving"]
            if (proving["vin"] != len(coins) - 1 or proving["preimage"] != proof.preimage.hex()
                    or tuple(proving["public_signals"]) != proof.public_signals
                    or proving["ordered_prevouts"] != b"".join(txin.outpoint() for txin in body.inputs).hex()):
                raise ValueError(f"{label}: companion proof used a different prepared signing view")
            final_request["proof"] = {"preimage": proof.preimage.hex(), "packet": proof.packet.hex(),
                                      "public_signals": list(proof.public_signals)}
            proofs[label] = proof
            details.update(proof_sha256=proof.proof_sha256, proof_packet_bytes=len(proof.packet),
                           public_signals=list(proof.public_signals), verifier_slot=companion.vout)
        assembled = adapter.dispatch(operation, "assemble", final_request)
        tx = Transaction.parse(bytes.fromhex(assembled["transaction"]))
        if replace(tx, inputs=tuple(replace(txin, script=b"") for txin in tx.inputs)) != body:
            raise ValueError(f"{label}: Foundry assembled a different candidate")
        successors = _selected_outputs(tx, len(tokens))
        expected_points = tuple(coin.outpoint.text() for coin in successors)
        returned = assembled["outpoints"] if operation in ("issue", "transfer") else (assembled["outpoint"],)
        if tuple(returned) != expected_points or assembled["outpoint"] != expected_points[0]:
            raise ValueError(f"{label}: Foundry returned different successor outpoints")
        views = [recognize(coin, key=key, sats=sats, frozen=frozen)
                 for coin, (key, sats, frozen) in zip(successors, tokens, strict=True)]
        ordinary = []
        if operation == "issue" and anchor.output.value > SUPPLY:
            ordinary.append(Output(anchor.output.value - SUPPLY, anchor.output.script))
        sponsor_change = sponsors[label].output.value - fee_sats
        if sponsor_change:
            ordinary.append(Output(sponsor_change, sponsor_lock))
        if tx.outputs[len(tokens):] != tuple(ordinary):
            raise ValueError(f"{label}: ordinary change differs from the issuer and fee sponsor amounts")
        record(label, tx, coins, tuple(role for role, key in signers), token_outputs=views, **details)
        if submit is not None:
            submit(label, tx, coins)
        transactions[label], previous[label] = tx, coins
        return successors

    def sponsor_request(label):
        return {"sponsor": _selected(sponsors[label]), "fee_sats": fee_sats,
                "sponsor_key": keys.public["operator"].hex()}

    def next_companion():
        for slot in range(BATCH_SLOTS):
            if slot not in consumed:
                consumed.append(slot)
                return UTXO(batch, slot)
        raise ValueError("no unused approved verifier slots in this lifecycle")

    def companion_request(companion):
        return {"companion": _selected(companion), "companion_key": keys.public["settle"].hex()}

    def transfer(label, inputs, holders, outputs):
        companion = next_companion()
        req = {**sponsor_request(label), **companion_request(companion),
               "token_inputs": [_selected(coin) for coin in inputs],
               "token_outputs": [{"holder_key": keys.public[key].hex(), "sats": sats} for key, sats in outputs]}
        coins = (*inputs, sponsors[label], companion)
        signers = tuple((f"holder-{vin}", key) for vin, key in enumerate(holders))
        signers = (*signers, ("sponsor", "operator"), ("verifier", "settle"))
        return assemble(label, "transfer", req, coins, signers,
                        tuple((key, sats, False) for key, sats in outputs), companion=companion)

    def manage(action, token, *, frozen):
        companion = next_companion()
        req = {**sponsor_request(action), **companion_request(companion), "token": _selected(token)}
        signers = (("manager", "review"), ("sponsor", "operator"), ("verifier", "settle"))
        return assemble(action, action, req, (token, sponsors[action], companion), signers,
                        (("alice", SUPPLY, frozen),), companion=companion)

    issue_request = {**sponsor_request("issue"), "anchor": _selected(anchor),
                     "issuer_key": keys.public["alice"].hex(), "holder_key": keys.public["alice"].hex()}
    initial, = assemble("issue", "issue", issue_request, (anchor, sponsors["issue"]),
                        (("issuer", "alice"), ("sponsor", "operator")), (("alice", SUPPLY, False),))
    first, second = transfer("split", (initial,), ("alice",), (("bob", 4_000), ("review", 6_000)))
    left, = transfer("left", (first,), ("bob",), (("alice", 4_000),))
    right, = transfer("right", (second,), ("review",), (("bob", 6_000),))
    if left.outpoint.txid == right.outpoint.txid:
        raise ValueError("merge branches must reach independently signed, distinct parent transactions")
    merged, = transfer("merge", (left, right), ("alice", "bob"), (("alice", SUPPLY),))
    frozen, = manage("freeze", merged, frozen=True)
    restored, = manage("unfreeze", frozen, frozen=False)

    try:
        next_companion()
    except ValueError as error:
        if str(error) != "no unused approved verifier slots in this lifecycle":
            raise
    else:
        raise ValueError("a seventh verified spend was allocated an approved unused slot")
    expected_slots = tuple(Outpoint(batch.txid_wire(), slot) for slot in range(BATCH_SLOTS))
    spent_slots = tuple(previous[stage][-1].outpoint for stage in STAGES[1:])
    if spent_slots != expected_slots or policy.approves_verifier(Outpoint(batch.txid_wire(), BATCH_SLOTS)):
        raise ValueError("lifecycle did not use exactly the approved verifier slots")

    report = {
        "scope": "CR04 Foundry lifecycle with test-only Groth16 companion proofs and deterministic test keys",
        "approval": asdict(approval), "capabilities": adapter.capabilities, "cases": rows,
        "chain_gang": metadata, "bsv_node_version": node.version if node else None,
        "companion_setup": json.loads((build.output / "build.json").read_bytes()),
        "proof_run_id": run_id, "zk_lineage": "not_run", "block_inclusion": "not_run",
        "spend_observation": "unknown",
        "verifier_slots": {"funding_txid": batch.txid(), "funded": BATCH_SLOTS, "consumed": len(spent_slots),
                           "remaining": 0, "scope": "the selected lifecycle graph",
                           "outpoints": [point.text() for point in spent_slots],
                           "vout_six_approved": False, "next_payment": "no_unused_approved_slot"},
        "restored_token_outpoint": restored.outpoint.text(),
    }
    return LifecycleResult(policy, transactions, previous, proofs, raw, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--proof-build", type=Path, help="reuse an existing test proving build")
    for name in ("spv_checkout", "linker_checkout", "circom", "snarkjs", "ptau"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path, required=True)
    parser.add_argument("--node", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    tools = ProofTools(*(getattr(args, name).resolve() for name in (
        "spv_checkout", "linker_checkout", "circom", "snarkjs", "ptau",
    )))
    keys = TestKeys()
    build = (load_build(args.proof_build, tools) if args.proof_build else
             setup(output=output / "proof", tools=tools, public_key=keys.public["settle"], policy_digest=RULE,
                   companion_sats=0))
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if args.node else None
    if node is not None and node.call("getconnectioncount", []) != 0:
        parser.error("Script replay requires a peerless regtest node")
    anchor, batch, sponsors = fixture_funding(build)
    result = replay_lifecycle(build, anchor=anchor, batch=batch, sponsors=sponsors, node=node)
    with lzma.open(output / "transactions.json.xz", "wt", encoding="utf-8") as destination:
        json.dump(result.raw, destination, sort_keys=True)
    (output / "report.json").write_text(json.dumps(result.report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
