"""Offline comparison only. Never replace a mined profile or publish a package."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest.mock import patch

import build_direct_fixed as packager
from namespace_project import direct_fixed_source as source
from namespace_project.direct_fixed_delivery import free_output, tx
from namespace_project.direct_fixed_wasm import DirectAuctionWasm
from verify_direct_fixed_delivery_node import auction_quotes, OPEN_FEE, BID_FEE, SETTLE_FEE, PROFILE
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import encode_num

PROJECT = packager.PROJECT
WEIGHTS = "direct_auction_weights.fth"


def rewards(directory, capacity):
    constants = {"direct-max-quote": source.MAX_QUOTE, "direct-max-total-weight": 17 * source.MAX_QUOTE,
                 "direct-max-table-bytes": capacity * 28}
    for i in range(3):
        constants[f"direct-reward-steps-{i}"] = min(256, max(0, capacity - i * 256))
    words = {k: source.builder.build_word("", "cell", lambda n=v: n) for k, v in constants.items()}
    forth = source.builder.ScriptBuilder.from_file(directory / WEIGHTS, vocabulary=words)
    return forth.emit("direct-append-rewards", b"")


def check_rows(code, capacity):
    # One sentinel under the fragment's four arguments. Include zero and mixed payouts.
    peak = 0
    def observe(stack, alt):
        nonlocal peak
        peak = max(peak, len(stack) + len(alt))

    outputs = []
    for count in (1, 2, 8, 32, 255, 256, 257, capacity):
        table = b"".join(i.to_bytes(20, "little") + i.to_bytes(8, "little") for i in range(1, count + 1))
        desc = sha256(table).digest() + (count * (count + 1) // 2).to_bytes(8, "little")
        for pot in (0, 1, 4200, source.MAX_QUOTE):
            result, alt = evaluate(code, [b"anchor", b"out", encode_num(pot), desc, table],
                                   observe_stack=observe)
            if alt or len(result) != 2 or result[0] != b"anchor":
                raise ValueError("unexpected reward stack")
            outputs.append(result[1])
    return outputs, peak


def auction(wasm, policy, count):
    # Synthetic Free parent and OP_TRUE sponsor. No wallet, signing or broadcast.
    quotes = auction_quotes(policy, count)
    fees = [OPEN_FEE] + [BID_FEE] * (count - 1) + [SETTLE_FEE]
    funding = tx.Transaction((tx.Input(b"f" * 32, 0),),
                             tuple(tx.Output(q + fee, b"\x51") for q, fee in zip([*quotes, 0], fees, strict=True)))
    previous = tx.Transaction((tx.Input(b"p" * 32, 0),), (free_output(policy),))
    sizes, effects = [], []
    for i, fee in enumerate(fees):
        options = dict(min_fee_sats=fee, max_fee_sats=fee)
        if i < count:
            options.update(bidder=bytes([i+1])*20, zone=bytes([i+2])*32)
        if i == 0:
            built = wasm.construct_open(policy, previous.serialize(), 0, funding.serialize(), i,
                                        gate_height=114, **options)
            table = built.opening_table
        elif i == count:
            built = wasm.construct_settle(policy, previous.serialize(), funding.serialize(), i, **options)
        else:
            built = wasm.construct_bid(policy, previous.serialize(), funding.serialize(), i, table,
                                       quote=quotes[i], prefix_payees=policy.prefix_payees, **options)
            table = built.successor_table
        candidate = built.transaction
        for index, witness in enumerate(built.covenant_script_sigs):
            candidate = candidate.with_script(index, witness)
        validate_at_heights(candidate, (previous, funding), spend_height=120+i, activation_height=2,
                            utxo_heights=[119+i]*len(built.covenant_script_sigs)+[110])
        sizes.append(len(candidate.serialize()))
        # Round IDs and the Lease's Free commitment necessarily change with the lock.
        if i < count:
            effects.append((table, [(o.value, o.script[2], o.script[35:139]) for o in candidate.outputs[:2]],
                            [o.serialize() for o in candidate.outputs[2:]]))
        else:
            lease, = candidate.outputs
            effects.append((lease.value, lease.script[2], lease.script[35:99], lease.script[132:]))
        previous = candidate
    return sizes, effects


def measure(project, target, count):
    profile = json.loads(PROFILE.read_bytes())
    payees = tuple(bytes.fromhex(k) for k in profile["prefix_payees"])
    directory = project / "forth" / "direct-fixed-experiment"
    with patch.object(source, "SOURCE", directory), patch.object(packager, "PROJECT", project):
        policy = source.compile_source(bytes.fromhex(profile["chain_id"]), payees)
        package = packager.build(PROJECT.parents[1], target)["package"]
    wasm = DirectAuctionWasm(target / "manifest.json", package["sha256"])
    code = rewards(directory, policy.max_rows)
    if policy.auction_code.count(code) != 1:
        raise ValueError("expected one embedded reward fragment")
    outputs, peak = check_rows(code, policy.max_rows)
    sizes, effects = auction(wasm, policy, count)
    stats = dict(capacity=policy.max_rows, fragment=len(code), fragment_peak_items=peak,
                 free=len(free_output(policy).script), lock=(target / "template.script").stat().st_size,
                 tx_bytes=sizes, total=sum(sizes), code_sha256=sha256(policy.auction_code).hexdigest())
    return stats, (outputs, effects, policy.auction_code.split(code), policy.lease_code)


def export_rewards(effects, path):
    # The last BID in these fixtures pays each prior bidder a positive amount.
    rows = len(effects) - 2
    table = effects[rows-1][0]
    payments = b"".join(effects[rows][2][-rows:])
    if len(table) != rows * 28 or len(payments) != rows * 34:
        raise ValueError("expected one P2PKH reward per row")
    total = sum(int.from_bytes(table[i+20:i+28], "little") for i in range(0, len(table), 28))
    old, new = (int.from_bytes(effects[i][1][0][2][52:60], "little") for i in (rows-1, rows))
    pot = new - old - sum(new // 64 + (new % 64 > i) - old // 64 - (old % 64 > i) for i in range(6))
    if sha256(table).digest() + total.to_bytes(8, "little") != effects[rows-1][1][0][2][-40:]:
        raise ValueError("prior table commitment differs")
    with path.open("xb") as file:
        file.write(total.to_bytes(8, "little") + pot.to_bytes(8, "little") + table + payments)


def main():
    parser = ArgumentParser()
    parser.add_argument("--reward-sample", type=Path)
    parser.add_argument("--participants", type=int, choices=(8, 32), default=8)
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        root = Path(temp)
        trial = root / "trial"
        for name in ("forth", "contract", "reference"):
            shutil.copytree(PROJECT / name, trial / name, ignore=shutil.ignore_patterns("target", "__pycache__"))
        path = trial / "forth" / "direct-fixed-experiment" / WEIGHTS
        prefix, marker, _ = path.read_text().partition(": direct-reward-step ")
        if not marker:
            raise ValueError("reward word missing")
        path.write_text(prefix + (PROJECT / "compact-rewards.fth").read_text())
        original, expected = measure(PROJECT, root / "original", args.participants)
        compact, actual = measure(trial, root / "compact", args.participants)
        if original["code_sha256"] != json.loads(PROFILE.read_bytes())["auction_lock_sha256"]:
            raise ValueError("baseline differs from archived policy")
        if expected != actual or original["capacity"] != compact["capacity"] or compact["lock"] >= original["lock"]:
            raise ValueError("compact comparison failed")
        if args.reward_sample:
            export_rewards(actual[1], args.reward_sample)
        print(json.dumps({"original": original, "compact": compact}, indent=2))


if __name__ == "__main__":
    main()
