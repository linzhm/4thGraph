"""Run the late-parent, relative sequence, conflict and reorg controls in regtest."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

from cryptography.hazmat.primitives.asymmetric import ec

REFERENCE = Path(__file__).resolve().parents[1] / "versions" / "reference-h1"
sys.path.insert(0, str(REFERENCE / "experiments"))

from e02_covenant import run as run_e02
from setup_race import SATOSHIS, Spend, address, check, isolated_node, p2pkh, pubkey, run_race, signature, sized

WINDOW = 5


def sequence_control(rpc, node):
    """Measure chain depth directly. P2PKH isolates transaction finality from the Poker verifier."""
    mint = ec.generate_private_key(ec.SECP256K1())
    receiver = ec.generate_private_key(ec.SECP256K1())
    lock = p2pkh(mint)
    payee = p2pkh(receiver)

    def mine(count):
        return [rpc("getblock", h, 1) for h in rpc("generatetoaddress", count, address(mint))]

    def entry(tx):
        return tx.entry(signature(mint, tx.digest()) + sized(pubkey(mint)))

    def submit(tx, *, accepted):
        result = rpc("sendrawtransaction", raw=tx["raw"], observe=True)
        check(result["rpc_ok"] == accepted, result)
        if accepted:
            check(result["response"] == tx["txid"], result)
        return {**tx, **result, "submission_height": rpc("getblockcount")}

    def confirmed(tx, block):
        check(tx["txid"] in block["tx"], (block, tx["txid"]))
        return {**tx, "height": block["height"], "block": block["hash"], "merkle_root": block["merkleroot"]}

    def observe_outpoint(parent, index):
        coin = rpc("gettxout", parent, index, "false")
        if not isinstance(coin, dict):
            return None
        return {
            "tip": coin["bestblock"],
            "confirmations": coin["confirmations"],
            "satoshis": int(coin["value"] * SATOSHIS),
        }

    coinbase_block = mine(101)[0]
    coinbase = rpc("getrawtransaction", coinbase_block["tx"][0], 1)
    amount = int(coinbase["vout"][0]["value"] * SATOSHIS)
    parent = entry(Spend(coinbase["txid"], 0, amount, lock,
                         ((90_000, lock), (90_000, lock), (amount - 182_000, lock))))
    parent_sent = submit(parent, accepted=True)
    child = entry(Spend(parent["txid"], 0, 90_000, lock, ((86_000, payee),), sequence=WINDOW))
    child_sent = submit(child, accepted=True)
    block = mine(1)[0]
    same_block_parent = confirmed(parent_sent, block)
    same_block_child = confirmed(child_sent, block)
    available_blocks = same_block_child["height"] - same_block_parent["height"]
    check(available_blocks == 0, available_blocks)
    check(observe_outpoint(parent["txid"], 0) is None, "early child failed to consume the input")

    response = entry(Spend(parent["txid"], 1, 90_000, lock, ((88_000, payee),)))
    competing_default = entry(Spend(parent["txid"], 1, 90_000, lock, ((87_000, lock),), sequence=WINDOW))
    response_sent = submit(response, accepted=True)
    conflict = submit(competing_default, accepted=False)
    check("conflict" in conflict["response"].lower(), conflict)
    response_block = mine(1)[0]
    response_receipt = confirmed(response_sent, response_block)
    spent = observe_outpoint(parent["txid"], 1)
    check(spent is None, spent)

    rpc("invalidateblock", response_block["hash"])
    restored = observe_outpoint(parent["txid"], 1)
    check(restored and restored["satoshis"] == 90_000, restored)
    next_block = mine(1)[0]
    reaccepted = confirmed(response_sent, next_block)
    check(next_block["hash"] != response_block["hash"], "expected a replacement block")
    check(observe_outpoint(parent["txid"], 1) is None, "response re-confirmation did not consume input")
    return {
        "node": node,
        "profile": "poker-timing-relative-sequence-control-v1",
        "expected_response_blocks": WINDOW,
        "observed_response_blocks": available_blocks,
        "coinbase": {"raw": coinbase["hex"], "txid": coinbase["txid"], "block": coinbase_block["hash"]},
        "cases": {
            "same_block_parent": same_block_parent,
            "same_block_sequence_five_child": same_block_child,
            "response": response_receipt,
            "competing_default": conflict,
            "response_reconfirmed": reaccepted,
        },
        "reorg": {"spent_before": spent, "restored": restored, "spent_after": None},
        "result": "relative-window-failed",
    }


def write_report(path, report):
    with path.open("x") as output:
        json.dump(report, output, indent=2)
        output.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    trace = json.loads((REFERENCE / "evidence/e02-replay.json").read_bytes())
    with isolated_node() as (rpc, node):
        write_report(args.output / "setup-race.json", run_race(rpc, node))
    with isolated_node("-minrelaytxfee=0", "-minminingtxfee=0") as (rpc, node):
        write_report(args.output / "late-parent.json", run_e02(rpc, node, trace, late_parent=True))
    with isolated_node() as (rpc, node):
        result = sequence_control(rpc, node)
        result["source_sha256"] = sha256(Path(__file__).read_bytes()).hexdigest()
    write_report(args.output / "relative-window.json", result)


if __name__ == "__main__":
    main()
