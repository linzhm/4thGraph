"""Drive #487's V8 relation at the signed graph's pre-SETTLE boundary."""
from argparse import ArgumentParser
from dataclasses import replace
from pathlib import Path
from struct import pack
import os
import subprocess
from tempfile import TemporaryDirectory

from check_history_v8 import (
    IMAGE, ROOT, _frame, _pair_state, frames, authenticate_receipt, read_bounded, rejected,
)
from namespace_project.direct_fixed_delivery import PreparedSpend, _prepare
from namespace_project.direct_fixed_lease import lease_state
from check_history_input import BUYER, replay, sponsor
from native_history_acceptance import lineage, require, tx


def prepare(directory):
    data = lineage()
    policy, anchors, seeds, journals = frames(data["name"])
    graph = [tx.Transaction.parse(bytes.fromhex(raw)) for raw in data["source_wire"]]
    require(graph[:4] == anchors[:4], "unexpected issuance path")
    tip, settle = graph[-2:]
    state, quote, gate = _pair_state(tip, policy)
    for role in (0, 1):
        require(settle.inputs[role].outpoint() == tx.Input(tip.txid_wire(), role).outpoint(),
                "settlement input differs from final BID")
    # Compare the complete existing V8 journal, including pair, round,
    # winner, Zone, quote, name, policy, schedule and zero delivery sentinel.
    frontier = bytearray(journals[0])
    require(frontier[8:40] == IMAGE and int.from_bytes(frontier[-4:], "little") == gate,
            "wrong V8 policy")
    frontier[212:244] = tip.txid_wire()
    frontier[276:368] = state[1:85] + pack("<Q", quote)
    delivered = lease_state(policy, settle.outputs[0])
    require(delivered.round_id + delivered.owner + delivered.zone == frontier[276:360], "wrong delivery")
    # Replace only the winner, then regenerate both ALL preimages on the same pair.
    coin = settle.outputs[0]
    wrong = replace(coin, script=coin.script[:35] + BUYER + coin.script[55:])
    require(lease_state(policy, wrong).owner != delivered.owner, "unchanged winner")
    candidate = replace(settle, outputs=(wrong,))
    funding = graph[0]
    args = _prepare(policy, candidate, tip, funding, funding.outputs[settle.inputs[2].vout],
                    (b"", b""), 5000)
    replay(PreparedSpend(*args).assemble(sponsor), (tip, funding), reject=True)

    def frame(t):
        return _frame({"transaction_hex": t.serialize().hex()})

    for name, raw in {
        "seed": seeds[0], "open": journals[0],
        "bids": pack("<H", 2) + frame(graph[5]) + frame(tip) + b"\x00",
        "frontier": frontier, "delivery": frame(settle),
        "heads": b"".join(bytes.fromhex(h["native_statement"]) for h in data["heads"]),
    }.items():
        (directory / name).write_bytes(raw)
    for i, raw in enumerate(data["signed_steps_wire"]):
        (directory / str(i)).write_bytes(_frame({"transaction_hex": raw}))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="fresh directory for the V8 extension")
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--host", type=Path)
    parser.add_argument("--host-sha256")
    args = parser.parse_args()
    if args.receipt and not (args.host and args.host_sha256):
        parser.error("receipt requires independently approved host and sha256")
    crate = ROOT / "resolver/fourthgraph/lineage_snark/recursive_bid"
    with TemporaryDirectory() as d:
        directory = Path(d)
        prepare(directory)
        if args.receipt:
            proof = read_bounded(args.receipt, 8 << 20)
            require(proof, "missing BID frontier receipt")
            journal = (directory / "frontier").read_bytes()
            authenticate_receipt(args, IMAGE, journal, proof, "full")
            for offset in (136, 212, 308, 436):  # root, pair, winner, name
                wrong = bytearray(journal)
                wrong[offset] ^= 1
                rejected("receipt journal differs", authenticate_receipt,
                         args, IMAGE, bytes(wrong), proof, "full")
            print("V8 host verified BID frontier and rejected four substitutions")

        subprocess.run(["cargo", "+1.94.1", "test", "--offline", "--locked", "-j1",
                        "--test", "native_settle", "--", "--ignored"],
                       cwd=crate, env=dict(os.environ, YNS_HISTORY=d), check=True)
        if args.export:
            args.export.mkdir(exist_ok=False)
            for name in ("open", "bids", "frontier", "delivery"):
                (args.export / name).write_bytes((directory / name).read_bytes())
