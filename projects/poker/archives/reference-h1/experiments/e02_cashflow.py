#!/usr/bin/env python3
"""Pay the exact H1 E02 replay amounts on BSV using fixed pre-signed spends."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import ec

from setup_race import SATOSHIS, Spend, address, check, isolated_node, p2pkh, pubkey, signature, sized


def joint_lock(keys, event=None):
    predicate = b"" if event is None else b"\xa8" + sized(sha256(event).digest()) + b"\x88"
    return predicate + b"\xad".join(sized(pubkey(key)) for key in reversed(keys)) + b"\xac"


def jointly_signed(tx, keys, event=None):
    unlock = b"".join(signature(key, tx.digest()) for key in keys)
    return unlock if event is None else unlock + push_event(event)


def push_event(event):
    check(len(event) <= 255, "fixture event exceeds the experiment's push size")
    return sized(event) if len(event) < 76 else b"\x4c" + bytes([len(event)]) + event


def totals(step):
    return [sum(payment.values()) for payment in step["paid_now"]]


def run(rpc, node, replay):
    check(replay["profile"] == "public-cards-v1" and replay["hand"] == "e02", "expected E02 replay")
    check(len(replay["steps"]) == 5, "expected five legal E02 events")
    fold_step, terminal = replay["steps"][3:]
    check(totals(fold_step) == [48000, 0, 0], "E02 fold payout mismatch")
    check(totals(terminal) == [0, 40000, 62000], "E02 default payout mismatch")
    check(terminal["default"] == {"seat": 1, "w": 22000, "deduction": 6000}, "E02 default amount mismatch")
    # The laboratory locks only an event digest; these are the public-card
    # fixture bytes. A real exit requires the complete validated share bundle.
    fold_event = bytes.fromhex(fold_step["event_hex"])
    terminal_event = bytes.fromhex(terminal["event_hex"])
    mint = ec.generate_private_key(ec.SECP256K1())
    players = [ec.generate_private_key(ec.SECP256K1()) for _ in range(3)]
    payees = [p2pkh(key) for key in players]
    initial, successor = joint_lock(players, fold_event), joint_lock(players[1:], terminal_event)
    cases = {}
    miner = address(mint)
    replacement_miner = address(ec.generate_private_key(ec.SECP256K1()))
    genesis_block = rpc("generatetoaddress", 101, miner)[0]
    parent = rpc("getrawtransaction", rpc("getblock", genesis_block, 1)["tx"][0], 1)
    amount = int(parent["vout"][0]["value"] * SATOSHIS)
    total = sum(totals(fold_step)) + sum(totals(terminal))
    left = sum(totals(terminal))
    fund = Spend(parent["txid"], 0, amount, p2pkh(mint),
                 ((total, initial), (amount - total - 1000, p2pkh(mint))))
    funding = fund.entry(signature(mint, fund.digest()) + sized(pubkey(mint)))
    fold = Spend(funding["txid"], 0, total, initial, ((totals(fold_step)[0], payees[0]), (left, successor)))
    fold_unlock = jointly_signed(fold, players, fold_event)
    exit_tx = fold.entry(fold_unlock)
    default = Spend(exit_tx["txid"], 1, left, successor,
                    tuple((value, payees[i]) for i, value in enumerate(totals(terminal)) if value), 105, 0xFFFFFFFE)
    default_unlock = jointly_signed(default, players[1:], terminal_event)
    ending = default.entry(default_unlock)
    bad = Spend(exit_tx["txid"], 1, left, successor,
                ((totals(terminal)[1], payees[1]), (totals(terminal)[2], payees[0])), 105, 0xFFFFFFFE)
    del players, mint

    def submit(label, entry, reject=None):
        response = rpc("sendrawtransaction", raw=entry["raw"], observe=True)
        cases[label] = {**entry, **response, "submission_height": rpc("getblockcount")}
        if reject is None:
            check(response["rpc_ok"] and response["response"] == entry["txid"], response)
        else:
            check(not response["rpc_ok"] and reject in response["response"], response)

    def confirm(label, expected, mining_address=miner):
        entry = cases[label]
        result = rpc("generatetoaddress", 1, mining_address, observe=True)
        check(result["rpc_ok"], result["response"])
        block = rpc("getblock", json.loads(result["response"])[0], 1)
        check(entry["txid"] in block["tx"], "expected spend was not mined")
        actual = rpc("getrawtransaction", entry["txid"], 1)
        outputs = [(int(item["value"] * SATOSHIS), item["scriptPubKey"]["hex"]) for item in actual["vout"]]
        check(outputs == [(value, script.hex()) for value, script in expected], (label, outputs))
        entry.update(height=block["height"], block=block["hash"], merkle_root=block["merkleroot"], outputs=outputs)

    submit("fund", funding)
    confirm("fund", fund.outputs)
    submit("fold", exit_tx)
    confirm("fold", fold.outputs)
    check(rpc("gettxout", funding["txid"], 0, "false") in (None, ""), "funding state should be spent")
    check(int(rpc("gettxout", exit_tx["txid"], 0, "false")["value"] * SATOSHIS) == 48_000,
          "fold payout must exist")
    rpc("generatetoaddress", 2, miner)
    submit("tampered_default", bad.entry(default_unlock), "OP_CHECKSIGVERIFY")
    submit("default", ending)
    confirm("default", default.outputs)
    check(rpc("gettxout", exit_tx["txid"], 1, "false") in (None, ""), "Default must consume the live pot")
    check(int(rpc("gettxout", exit_tx["txid"], 0, "false")["value"] * SATOSHIS) == 48_000,
          "Default must leave the earlier fold payout intact")
    original_confirmation = cases["default"]["block"]
    rpc("invalidateblock", original_confirmation)
    restored = rpc("gettxout", exit_tx["txid"], 1, "false")
    check(int(restored["value"] * SATOSHIS) == left, "reorg must restore the live state")
    check(rpc("gettxout", ending["txid"], 0, "false") in (None, ""), "detached payment must lose confirmation")
    in_pool = ending["txid"] in rpc("getrawmempool")
    if not in_pool:
        submit("default_after_reorg", ending)
    else:
        cases["default_after_reorg"] = {**ending, "observed_in_mempool_after_invalidation": True}
    confirm("default_after_reorg", default.outputs, replacement_miner)
    check(cases["default_after_reorg"]["block"] != original_confirmation, "expected a different block")
    check(rpc("gettxout", exit_tx["txid"], 1, "false") in (None, ""), "default must spend the restored state")
    return {"profile": "poker-e02-presigned-cashflow-v1", "node": node,
            "reorg": {"invalidated_block": original_confirmation, "restored_state_satoshis": left,
                      "transaction_id_unchanged": cases["default_after_reorg"]["txid"] == ending["txid"]},
            "fixture_profile": replay["profile"], "fixture_terminal_hash": terminal["state_hash"],
            "funded_parent": {"txid": parent["txid"], "block": genesis_block, "raw": parent["hex"]},
            "rules": {"fold": fold_step["state_hash"], "terminal": terminal["state_hash"]},
            "locks": [{"sha256": sha256(script).hexdigest(), "bytes": len(script)}
                      for script in (initial, successor)],
            "fees_satoshis": {"fund": 1000, "fold": 0, "default": 0},
            "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    replay_bytes = args.replay.read_bytes()
    with isolated_node("-minrelaytxfee=0", "-minminingtxfee=0") as (rpc, node):
        evidence = run(rpc, node, json.loads(replay_bytes))
    evidence["replay_file_sha256"] = sha256(replay_bytes).hexdigest()
    evidence["source_sha256"] = {path.name: sha256(path.read_bytes()).hexdigest() for path in
                                (Path(__file__), Path(__file__).with_name("setup_race.py"))}
    with args.evidence.open("x") as output:
        json.dump(evidence, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
