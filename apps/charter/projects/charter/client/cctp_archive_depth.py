"""Offline depth observations for two pinned regtest snapshots. No payout."""

import json
import lzma

from burn_receipt import BurnReceipt
from charter_two_slot_case import ARCHIVE_SHA256, SUMMARY_SHA256, approved_bytes
from foundry_archive_preview import ROOT
from shared.transaction import Transaction, hash256
from spv_payment import RegtestHeaderChain, read_packet

# Fixture checkpoints only. Never promote an archive tip to a live chain selection.
TIPS = {
    "partial-burn": "64f513549d5b3e2fe7ff1d51566f00f962e7169e903f5f12fd4dea28ca5eea8e",
    "full-burn": "26faee8f7c74eee3bee234fe3a163368f95da7f350f18cb4d772e2249bd1998a",
}


def check_depth(chain, packet, *, selected_tip, expected_txid, vout, expected_output, minimum):
    if type(minimum) is not int or minimum < 1 or packet is None:
        raise ValueError("missing inclusion or depth policy")
    if hash256(chain.headers[-1])[::-1].hex() != selected_tip:
        raise ValueError("unselected tip")
    tx, depth = packet.open(chain)
    if (tx.txid() != expected_txid or type(vout) is not int or not 0 <= vout < len(tx.outputs)
            or tx.outputs[vout] != expected_output):
        raise ValueError("different settlement output")
    if depth < minimum:
        raise ValueError("insufficient confirmations")
    return depth


def observe():
    report = json.loads(approved_bytes(ROOT / "summary.json", SUMMARY_SHA256, "summary"))
    data = json.loads(lzma.decompress(approved_bytes(ROOT / "packets.json.xz", ARCHIVE_SHA256, "archive")))
    results = {}
    for name, tip in TIPS.items():
        row = data["actions"][name]
        chain = RegtestHeaderChain(tuple(map(bytes.fromhex, data["headers"][:row["tip"] + 1])))
        packet = read_packet(chain, row["payment"])
        txid = report["transactions"][name]["txid"]
        release, = [item for item in report["releases"] if item["burn_txid"] == txid]
        block = hash256(packet.inclusion.header)[::-1].hex()
        if block != release["burn_blockhash"] or release["burn_vout"] != 2:
            raise ValueError("different burn block or event")
        burn = BurnReceipt.parse(Transaction.parse(packet.raw).outputs[2])
        if burn.quantity != release["quantity"]:
            raise ValueError("different quantity")
        depth = check_depth(chain, packet, selected_tip=tip, expected_txid=txid,
                            vout=2, expected_output=burn.output(), minimum=release["confirmation_depth_policy"])
        results[name] = dict(burn_txid=txid, burn_vout=2, units=burn.quantity, block=block,
                             height=packet.inclusion.height, tip=tip, tip_height=len(chain.headers) - 1,
                             archive_confirmations=depth, live_finality=None, state="pending_finality")
    return results


if __name__ == "__main__":
    print(json.dumps(observe(), indent=2))
