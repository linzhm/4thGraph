"""Mine A/B gates using the genuine Origin proof in a fresh peerless BSV regtest."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys
from time import perf_counter

from ecdsa import SECP256k1, SigningKey
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256, preimage_forkid
from fourthgraph.workflow.protocol import BINDING_CODE, FLAG, OUTPUTS_HASH, begin, check_field, finish, single_input

from combined_origin import assemble, load_profile
from handoff_output import descriptor

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from regtest_split import PIN as NODE_PIN, with_isolated_node
from run_split import p2pk


TAG = b"4GL1-origin-receipt"
FUND_SATS = 25_000
RECEIPT_SATS = 1_000


def receipt(outpoint, state, recipient_lock):
    return Output(RECEIPT_SATS, push(TAG + outpoint + state) + asm("OP_DROP") + recipient_lock)


def gate(outpoint, predicate, conserve, recipient_lock):
    slot = bytes([0xd7]) * 53
    prefix, suffix = receipt(outpoint, slot, recipient_lock).serialize().split(slot)
    # at entry: BSB22 proof fields, signed producer descriptor, actual A/B preimage.
    # Origin returns the exact checked output state and leaves that preimage intact.
    return (begin((2,)) + single_input() + assemble(outpoint, predicate, conserve)
            + push(prefix) + asm("OP_SWAP OP_CAT") + push(suffix) + asm("OP_CAT OP_HASH256")
            + check_field(OUTPUTS_HASH) + finish())


def run(node, profile, directory):
    assert node.call("getblockcount", []) == 0 and node.call("getconnectioncount", []) == 0
    node.call("generate", [101])
    predicate, proof_args, conserve = profile
    recipient = p2pk(SigningKey.generate(curve=SECP256k1))
    rows = [descriptor(i, directory) for i in range(2)]
    funding_outputs = tuple(Output(FUND_SATS, gate(fields[-1], predicate, conserve, recipient)) for _, fields in rows)

    def mine(tx):
        start = perf_counter()
        assert node.call("sendrawtransaction", [tx.serialize().hex()]) == tx.txid()
        assert tx.txid() in node.call("getrawmempool", [])
        block_id, = node.call("generate", [1])
        block = node.call("getblock", [block_id])
        assert len(block["tx"]) == 2 and block["tx"][1] == tx.txid()
        header = bytes.fromhex(node.call("getblockheader", [block_id, False]))
        assert hash256(header)[::-1].hex() == block_id
        assert header[36:68] == hash256(bytes.fromhex(block["tx"][0])[::-1] + tx.txid_wire())
        assert bytes.fromhex(node.call("getblock", [block_id, False])).endswith(tx.serialize())
        return {"txid": tx.txid(), "height": block["height"], "block": block_id, "bytes": len(tx.serialize()),
                "submit_and_mine_s": perf_counter() - start}

    funded = node.call("fundrawtransaction", [Transaction((), funding_outputs).serialize().hex(),
                                               {"changePosition": 2, "feeRate": 0.00002}])
    wallet = node.call("signrawtransaction", [funded["hex"]])
    assert wallet["complete"]
    funding = Transaction.parse(bytes.fromhex(wallet["hex"]))
    assert funding.outputs[:2] == funding_outputs
    funded_row = mine(funding)

    receipts = []
    for i, (producer, fields) in enumerate(rows):
        outpoint, state = fields[-1], fields[6+i]
        tx = Transaction((Input(funding.txid_wire(), i),), (receipt(outpoint, state, recipient),))
        p = preimage_forkid(tx, 0, funding.outputs[i].value, BINDING_CODE, FLAG)
        witness = proof_args + b"".join(map(push, (*fields[:-1], p)))
        tx = tx.with_script(0, witness)
        heights = {"spend_height": node.call("getblockcount", []) + 1, "activation_height": 2,
                   "utxo_heights": [funded_row["height"]]}
        validate_at_heights(tx, [funding], **heights)
        start = perf_counter()
        assert node.verdicts(tx, [funding], **heights, timeout_us=60_000_000) == [True]
        verify_s = perf_counter() - start
        row = mine(tx)
        live = node.call("gettxout", [tx.txid(), 0, False])
        assert live and live["scriptPubKey"]["hex"] == tx.outputs[0].script.hex()
        assert node.call("gettxout", [funding.txid(), i, False]) is None
        row.update(selected_outpoint=f"{producer.txid()}:{i}", units=int.from_bytes(state[8:16], "little"),
                   verifier_lock_bytes=len(funding.outputs[i].script), witness_bytes=len(witness),
                   verify_script_s=verify_s, receipt_live_at_observed_tip=True)
        receipts.append(row)
    assert node.call("getconnectioncount", []) == 0
    return {"scope": "fresh peerless BSV regtest verified and funded the A/B receipts; original producer lives in the historical offline fixture",
            "node_binary_sha256": NODE_PIN, "parent_utxo_chain_inclusion_and_unspent_verified": False,
            "settlement_spend_of_original_tokens_tested": False, "funding": funded_row, "receipts": receipts}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("bitcoind", type=Path)
    parser.add_argument("--results", type=Path, default=Path(__file__).resolve().parent / "results")
    parser.add_argument("--vk-pin", required=True)
    args = parser.parse_args()
    profile = load_profile(args.results, args.vk_pin)
    settings = ("-maxstdtxvalidationduration=60000", "-maxnonstdtxvalidationduration=120000",
                "-maxtxnvalidatorasynctasksrunduration=240000")
    report = with_isolated_node(args.bitcoind, lambda node: run(node, profile, args.results), settings)
    report["regtest_timeout_settings"] = list(settings)
    print(json.dumps(report, indent=2))
