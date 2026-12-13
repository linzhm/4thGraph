"""Replay a signed CR04 issuance and Foundry management with a real test Groth16 companion."""

import argparse
from dataclasses import asdict, replace
from hashlib import new, sha256
import json
import lzma
import os
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata, chain_verdict
from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.script import push
from projects.coloroot.protocol.spend import UTXO, build_spend, signing_request
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.replay.workflow import TestKeys
from shared.token_foundry import UnsupportedCapability

from projects.coloroot.contract.foundry_management import management_adapter, management_pin
from projects.coloroot.protocol.managed import ManagedSettlementPolicy, managed_script_code, managed_token_output
from projects.coloroot.protocol.token import SIGHASH
from prover import ProofTools, setup


RULE = bytes.fromhex("c9c60adbe2bb8f70b5802647dba34f309d2c9d1bd848fc1dedd9d904ee469e7f")
SCRIPT_SHA256 = "a94e84806ce8b518f9749ac9f4b429b6c9a5728851293f2236c616fe02fa25d2"
ANCHOR_TX = bytes.fromhex("0200000001172068fcc5fab7e936c4449cfac84b4df314cfdac5867a6d30e9f26aa202f9eb"
                          "0000000000ffffffff0110270000000000001976a914efb0b15e599cfe56ddbd7e6a15194db332d2caf388ac00000000")
FEE_SATS = 1_000


def funding(label, *outputs):
    return Transaction((Input(sha256(f"Coloroot/test/managed/{label}".encode()).digest(), 0),), outputs)


def replay(root, tools, *, node=None):
    from ecdsa.util import sigencode_der_canonize

    metadata = chain_metadata()
    if metadata["commit"] != CONTEXT_PIN or sha256(managed_script_code()).hexdigest() != SCRIPT_SHA256:
        raise ValueError("expected the pinned replay engine and compiled CR04 covenant")
    keys = TestKeys()
    started = perf_counter()
    build = setup(output=root / "proof", tools=tools, public_key=keys.public["settle"], policy_digest=RULE,
                  companion_sats=0)
    setup_seconds = perf_counter() - started
    anchor = UTXO(Transaction.parse(ANCHOR_TX), 0)
    batch = funding("batch", *(Output(0, build.verifier_lock) for _ in range(6)))
    policy = ManagedSettlementPolicy(anchor.outpoint, RULE, batch.txid_wire(), keys.public["review"],
                                     build.verifier_field_hash)
    approval = management_pin(policy)
    adapter = management_adapter(policy, approved=approval)
    source_lock = p2pkh_lock(new("ripemd160", sha256(keys.public["operator"]).digest()).digest())
    sponsors = tuple(UTXO(funding(label, Output(30_000, source_lock)), 0)
                     for label in ("issue-fee", "freeze-fee", "unfreeze-fee"))
    graph, rows = {}, {}

    def record(action, tx, coins, roles, *, expected=None, **details):
        parents = tuple(coin.parent for coin in coins)
        if tuple(item.outpoint() for item in tx.inputs) != tuple(Input(coin.outpoint.txid, coin.vout).outpoint()
                                                                  for coin in coins):
            raise ValueError(f"{action}: transaction selected a different set of parents")
        expected = expected or [True] * len(coins)
        chain_ok = chain_verdict(tx, parents)
        node_results = node.verdicts(tx, parents, timeout_us=15_000_000) if node else None
        if chain_ok != all(expected) or (node and node_results != expected):
            raise ValueError(f"{action}: unexpected complete-input verdict: {chain_ok}, {node_results}")
        fee = sum(coin.output.value for coin in coins) - sum(output.value for output in tx.outputs)
        if fee != FEE_SATS:
            raise ValueError(f"{action}: ordinary sponsor did not cover the exact fee")
        for related in (tx, *parents):
            graph[related.txid()] = related.serialize().hex()
        rows[action] = {"txid": tx.txid(), "tx_bytes": len(tx.serialize()), "fee_sats": fee,
                        "inputs": [{"vin": vin, "role": role, "outpoint": coin.outpoint.text(),
                                    "sats": coin.output.value} for vin, (role, coin) in enumerate(zip(roles, coins, strict=True))],
                        "chain_gang_complete": chain_ok, "node_verifyscript_inputs": node_results, **details}

    def recognize(token, *, frozen):
        context = {"transaction": token.parent.serialize(), "outpoint": token.outpoint.text()}
        result = adapter.dispatch("recognize", "validate", context)
        actual = dict(result.original)
        wanted = {"status": "Match", "outpoint": token.outpoint.text(), "frozen": frozen, "units": anchor.output.value,
                  "carrier_sats": anchor.output.value, "holder": keys.public["bob"].hex(),
                  "issuance_anchor": anchor.outpoint.text(), "rule_sha256": RULE.hex()}
        if actual != wanted:
            raise ValueError("Foundry recognition differs from the exact approved successor")
        return actual

    sponsor = sponsors[0]
    initial = managed_token_output(policy, keys.public["bob"], anchor.output.value)
    issue = build_spend((anchor, sponsor), (initial, Output(sponsor.output.value - FEE_SATS, source_lock)))
    for vin, (coin, name) in enumerate(((anchor, "alice"), (sponsor, "operator"))):
        signer = signing_request("issue-fixture", issue, vin, coin, name, keys.public[name], SIGHASH, coin.output.script)
        issue = issue.with_script(vin, push(keys.sign(signer) + bytes((SIGHASH,))) + push(keys.public[name]))
    token = UTXO(issue, 0)
    record("issue_fixture", issue, (anchor, sponsor), ("issuance_anchor", "ordinary_sponsor"),
           recognized_output=recognize(token, frozen=False))

    def selected(coin):
        return {"transaction": coin.parent.serialize().hex(), "vout": coin.vout}

    def reject(callback, error_type, message):
        try:
            callback()
        except error_type as error:
            if message in str(error):
                return True
            raise
        raise ValueError(f"expected rejection: {message}")

    controls = {"wrong_artifact": reject(lambda: management_adapter(policy, approved=replace(
        approval, artifact_sha256="00" * 32)), ValueError, "locally approved artifact")}
    controls["outpoint_mismatch"] = adapter.dispatch("recognize", "validate", {
        "transaction": issue.serialize(), "outpoint": f"{'00' * 32}:0",
    }).status == "CandidateMismatch"
    for action in ("burn", "seize"):
        controls[action] = reject(lambda: adapter.dispatch(action, "prepare", {}), UnsupportedCapability,
                                  "unsupported token capability")

    previous_proof = None
    run_id = uuid4().hex
    for index, action in enumerate(("freeze", "unfreeze")):
        sponsor, companion = sponsors[index + 1], UTXO(batch, index)
        coins = token, sponsor, companion
        request = {"token": selected(token), "sponsor": selected(sponsor), "companion": selected(companion),
                   "fee_sats": FEE_SATS, "sponsor_key": keys.public["operator"].hex(),
                   "companion_key": keys.public["settle"].hex()}
        prepared = adapter.dispatch(action, "prepare", request)
        body = Transaction.parse(bytes.fromhex(prepared["transaction"]))
        started = perf_counter()
        proof = build.prove(body, companion, label=f"foundry-{run_id}-{action}")
        seconds = perf_counter() - started
        if (proof.preimage.hex(), list(proof.public_signals)) != (prepared["proving"]["preimage"],
                                                                 prepared["proving"]["public_signals"]):
            raise ValueError("proof used a different Foundry signing view")
        roles = {"manager": "review", "sponsor": "operator", "verifier": "settle"}
        signatures = {}
        for row in prepared["signing"]:
            key = roles[row["role"]]
            if (row["key"] != keys.public[key].hex() or row["sighash"] != "41"
                    or row["outpoint"] != coins[row["vin"]].outpoint.text()):
                raise ValueError("Foundry offered a different signer or outpoint")
            signatures[row["role"]] = keys.keys[key].sign_digest_deterministic(
                bytes.fromhex(row["digest"]), hashfunc=sha256, sigencode=sigencode_der_canonize).hex()
        material = {"preimage": proof.preimage.hex(), "packet": proof.packet.hex(),
                    "public_signals": list(proof.public_signals)}
        final = {**request, "candidate": prepared["candidate"], "signatures": signatures, "proof": material}
        assembled = adapter.dispatch(action, "assemble", final)
        tx = Transaction.parse(bytes.fromhex(assembled["transaction"]))
        token = UTXO(tx, 0)
        if assembled["outpoint"] != token.outpoint.text() or replace(tx, inputs=tuple(
                replace(txin, script=b"") for txin in tx.inputs)) != body:
            raise ValueError("Foundry assembled a different transaction candidate")
        input_roles = "token_manager", "ordinary_sponsor", "groth16_companion"
        record(action, tx, coins, input_roles, recognized_output=recognize(token, frozen=index == 0),
               proof_sha256=proof.proof_sha256, proof_packet_bytes=len(proof.packet), prover_seconds=seconds,
               public_signals=list(proof.public_signals), unsigned_body_sha256=prepared["candidate"])
        if previous_proof is None:
            controls["changed_candidate"] = reject(lambda: adapter.dispatch(action, "assemble", {
                **final, "fee_sats": FEE_SATS + 1}), ValueError, "candidate changed")
            wrong_signature = keys.keys["bob"].sign_digest_deterministic(
                bytes.fromhex(prepared["signing"][0]["digest"]), hashfunc=sha256, sigencode=sigencode_der_canonize)
            controls["holder_cannot_manage"] = reject(lambda: adapter.dispatch(action, "assemble", {
                **final, "signatures": {**signatures, "manager": wrong_signature.hex()}}), ValueError,
                "invalid detached signature for manager")
        else:
            controls["stale_proof_statement"] = reject(lambda: adapter.dispatch(action, "assemble", {
                **final, "proof": {**material, "public_signals": list(previous_proof.public_signals)}}), ValueError,
                "different companion signing view")
            stale = adapter.dispatch(action, "assemble", {
                **final, "proof": {**material, "packet": previous_proof.packet.hex()},
            })
            record("stale_proof_packet", Transaction.parse(bytes.fromhex(stale["transaction"])), coins, input_roles,
                   expected=[True, True, False], failure="groth16_companion_vin_2")
        previous_proof = proof

    if not all(controls.values()):
        raise ValueError("a Foundry control did not reject")
    with lzma.open(root / "transactions.json.xz", "xt", encoding="utf-8") as destination:
        json.dump(graph, destination, sort_keys=True)
    return {"scope": "offline CR04 Foundry management with deterministic fixture keys and test-only Groth16 setup",
            "approval": asdict(adapter.pin), "capabilities": adapter.capabilities, "proof_run_id": run_id,
            "controls": controls, "cases": rows,
            "companion_setup": json.loads((build.output / "build.json").read_bytes()), "setup_seconds": setup_seconds,
            "chain_gang": metadata, "bsv_node_version": node.version if node else None,
            "zk_lineage": "not_run", "block_inclusion": "not_run", "spend_observation": "unknown"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    for name in ("spv_checkout", "linker_checkout", "circom", "snarkjs", "ptau"):
        parser.add_argument("--" + name.replace("_", "-"), required=True, type=Path)
    parser.add_argument("--node", action="store_true")
    args = parser.parse_args()
    tools = ProofTools(args.spv_checkout, args.linker_checkout, args.circom, args.snarkjs, args.ptau)
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if args.node else None
    if node and node.call("getconnectioncount", []) != 0:
        parser.error("Script replay requires a peerless regtest node")
    report = replay(args.output.resolve(), tools, node=node)
    (args.output / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
