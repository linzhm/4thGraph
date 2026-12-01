"""Spend one approval UTXO and verify Origin once for two exact receipt outputs."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter, process_time

from ecdsa import SECP256k1, SigningKey
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256, preimage_forkid
from fourthgraph.workflow.protocol import BINDING_CODE, FLAG, OUTPUTS_HASH, begin, check_field, finish, single_input
from tx_engine import Context, Script

from combined_origin import load_profile
from handoff_output import FIELDS, Stack, add_int, calculate_effect, descriptor, emit_handoff
from mimc_effect import effect_script
from regtest_origin import FUND_SATS, RECEIPT_SATS, p2pk, receipt, with_isolated_node
from script_verifier import split_scalar


HERE = Path(__file__).resolve().parent
NODE_SETTINGS = ("-maxstdtxvalidationduration=60000", "-maxnonstdtxvalidationduration=120000",
                 "-maxtxnvalidatorasynctasksrunduration=240000")


def outpoints(zero):
    assert len(zero) == 36 and zero[32:] == bytes(4)
    return zero, zero[:32] + b"\x01\0\0\0"


def batch_lock(zero, recipients, predicate, conserve, hash_script):
    b = Stack(FIELDS[:-1])
    b.push(zero)
    b.bind("selected")
    emit_handoff(b)
    states = ("out0", "out1")
    b.num(2)
    b.num(2)
    for pair in (("in0", "in1"), states):
        for row in pair:
            add_int(b, row, 8, 8)
        b.num(0)
        b.num(0)
    b.emit(conserve, 10, 1)
    b.op("OP_VERIFY", 1, 0)

    parts = []
    for point, row, owner in zip(outpoints(zero), states, recipients, strict=True):
        slot = b"\xd7" * 53
        pre, post = receipt(point, slot, owner).serialize().split(slot)
        parts.extend((pre, row, post))
    b.gather(*parts)
    b.op("OP_HASH256", 1)
    b.bind("receipt_hash")

    calculate_effect(b, hash_script)
    b.get("receipt_hash")
    b.op("OP_TOALTSTACK", 1, 0)
    b.op("OP_TOALTSTACK", 1, 0)
    while b.stack:
        b.drop()
    b.op("OP_FROMALTSTACK", 0)
    return (begin((2,)) + single_input() + bytes(b.code) + split_scalar() + predicate
            + asm("OP_VERIFY OP_FROMALTSTACK") + check_field(OUTPUTS_HASH) + finish())


def replay_controls(lock, proof_args, fields, preimage, outputs):
    body = lock.removesuffix(finish()) + asm("OP_FROMALTSTACK OP_DROP OP_1")

    def passes(rows, p):
        witness = proof_args + b"".join(map(push, (*rows[:-1], p)))
        vm = Context(script=Script(witness), lock_script=Script(body), tx_version=2)
        return (vm.evaluate(quiet=True) and vm.get_stack().size() == 1 and vm.get_altstack().size() == 0)

    times = []
    for _ in range(3):
        start = process_time()
        assert passes(fields, preimage)
        times.append(process_time() - start)

    def with_outputs(replacement):
        digest = hash256(b"".join(o.serialize() for o in replacement))
        return preimage[:OUTPUTS_HASH] + digest + preimage[OUTPUTS_HASH+32:]

    wrong_recipient = Output(outputs[0].value, outputs[0].script[:-35] + outputs[1].script[-35:])
    for bad in (outputs[::-1], outputs[:1], (outputs[0], outputs[0]),
                (Output(RECEIPT_SATS+1, outputs[0].script), outputs[1]), (wrong_recipient, outputs[1])):
        assert not passes(fields, with_outputs(bad))
    altered = (*fields[:4], fields[4][:8]+b"\x1a"+fields[4][9:], fields[5][:8]+b"\x2b"+fields[5][9:], *fields[6:])
    assert not passes(altered, preimage), "conserving but different state passed old proof"
    return {"vm_median_cpu_s": median(times), "inert_rejections": ["swapped_receipts", "omitted_receipt",
            "duplicate_receipt", "changed_receipt_satoshis", "changed_receipt_recipient", "changed_inputs_preserving_total"]}


def run(node, profile, directory, hash_script):
    assert node.call("getblockcount", []) == 0 and node.call("getconnectioncount", []) == 0
    node.call("generate", [101])
    predicate, proof_args, conserve = profile
    producer, fields = descriptor(0, directory)
    points = outpoints(fields[-1])
    recipients = tuple(p2pk(SigningKey.generate(curve=SECP256k1)) for _ in range(2))
    lock = batch_lock(points[0], recipients, predicate, conserve, hash_script)
    fund = Output(2*FUND_SATS, lock)

    def mine(tx):
        assert node.call("sendrawtransaction", [tx.serialize().hex()]) == tx.txid()
        assert tx.txid() in node.call("getrawmempool", [])
        block_id, = node.call("generate", [1])
        block = node.call("getblock", [block_id])
        assert len(block["tx"]) == 2 and block["tx"][1] == tx.txid()
        raw = bytes.fromhex(node.call("getblock", [block_id, False]))
        assert hash256(raw[:80])[::-1].hex() == block_id and raw.endswith(tx.serialize())
        assert raw[36:68] == hash256(bytes.fromhex(block["tx"][0])[::-1] + tx.txid_wire())
        return {"txid": tx.txid(), "height": block["height"], "block": block_id, "bytes": len(tx.serialize())}

    funded = node.call("fundrawtransaction", [Transaction((), (fund,)).serialize().hex(),
                                              {"changePosition": 1, "feeRate": 0.00002}])
    wallet = node.call("signrawtransaction", [funded["hex"]])
    assert wallet["complete"]
    funding = Transaction.parse(bytes.fromhex(wallet["hex"]))
    assert funding.outputs[0] == fund
    confirmed_funding = mine(funding)

    outputs = tuple(receipt(op, state, owner) for op, state, owner in zip(points, fields[6:8], recipients, strict=True))
    tx = Transaction((Input(funding.txid_wire(), 0),), outputs)
    p = preimage_forkid(tx, 0, fund.value, BINDING_CODE, FLAG)
    witness = proof_args + b"".join(map(push, (*fields[:-1], p)))
    tx = tx.with_script(0, witness)
    heights = {"spend_height": confirmed_funding["height"] + 1, "activation_height": 2,
               "utxo_heights": [confirmed_funding["height"]]}
    validate_at_heights(tx, [funding], **heights)
    start = perf_counter()
    assert node.verdicts(tx, [funding], **heights, timeout_us=60_000_000) == [True]
    script_s = perf_counter() - start
    confirmed_batch = mine(tx)
    assert node.call("gettxout", [funding.txid(), 0, False]) is None
    receipts = []
    for i, out in enumerate(outputs):
        live = node.call("gettxout", [tx.txid(), i, False])
        assert live and live["scriptPubKey"]["hex"] == out.script.hex()
        receipts.append({"receipt_outpoint": f"{tx.txid()}:{i}", "producer_outpoint": f"{producer.txid()}:{i}",
                         "units": int.from_bytes(fields[6+i][8:16], "little"), "recipient_script": recipients[i].hex()})
    assert node.call("getconnectioncount", []) == 0
    return {"scope": "one approval input and two receipt outputs; historical token liveness and later settlement not tested",
            "approval_verifications": 1, "lock_bytes": len(lock), "lock_sha256": sha256(lock).hexdigest(),
            "verifier_predicate_bytes": len(predicate), "effect_script_bytes": len(hash_script),
            "witness_bytes": len(witness), "preparation_fee_satoshis": fund.value-sum(o.value for o in outputs),
            "funding": confirmed_funding, "prepare_batch": confirmed_batch, "node_verify_rpc_s": script_s,
            "receipts_live_at_observed_tip": receipts, "node_settings": list(NODE_SETTINGS),
            **replay_controls(lock, proof_args, fields, p, outputs)}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("bitcoind", type=Path)
    parser.add_argument("--results", type=Path, default=HERE / "results")
    parser.add_argument("--vk-pin", required=True)
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--optimized", action="store_true", help="minimize byte size")
    variant.add_argument("--fast", action="store_true", help="use faster measured component configurations")
    args = parser.parse_args()
    if args.optimized or args.fast:
        from mimc_effect_compact import effect_script as compact_effect
        from verifier_size_audit import optimized_predicate
        profile = load_profile(args.results, args.vk_pin, lambda doc: optimized_predicate(doc, 3 if args.fast else 2))
        effect = compact_effect(reduce_every=1 if args.fast else 2)
    else:
        profile = load_profile(args.results, args.vk_pin)
        effect = effect_script()
    report = with_isolated_node(args.bitcoind, lambda node: run(node, profile, args.results, effect), NODE_SETTINGS)
    report.update(vk_sha256=args.vk_pin, proof_sha256=sha256((args.results / "origin.proof").read_bytes()).hexdigest())
    print(json.dumps(report, indent=2))
