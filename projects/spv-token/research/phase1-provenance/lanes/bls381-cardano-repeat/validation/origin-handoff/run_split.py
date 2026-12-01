"""Offline A/B receipt -> S template validation with ephemeral test keys."""

from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from time import perf_counter

from ecdsa import SECP256k1, SigningKey
from ecdsa.util import sigencode_der_canonize
from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Transaction, compact, hash256, preimage_forkid
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import SourceCompiler
from fourthgraph.workflow.protocol import (
    BINDING_CODE, CURRENT_OUTPOINT, FLAG, OUTPUTS_HASH, PREVOUTS_HASH, LOCKTIME as LOCKTIME_OFFSET,
    check_field,
    authorize, begin, copy_preimage, field, finish,
)
from tx_engine import Context, Script


WORKSPACE = Path(os.environ.get("SPV_WORKSPACE", "/workspace"))
sys.path[:0] = [str(WORKSPACE / "spv-token-b-direct-enforced/script"),
                str(WORKSPACE / "4thGraph-spv-stage1-research/projects/groth16/reference"),
                str(WORKSPACE / "4thGraph-spv-stage1-research")]
from integrated import Stack

TOKEN_TAG = b"demo-token"
RECEIPT_TAG = b"demo-receipt"
TOKEN_SATS = 2_000
RECEIPT_SATS = 900
SEQUENCE = bytes.fromhex("ffffffff")
LOCKTIME = bytes(4)
VERSION = bytes.fromhex("02000000")
CHANGE = 3_100


def pub(key):
    return key.verifying_key.to_string("compressed")


def p2pk(key):
    return push(pub(key)) + asm("OP_CHECKSIG")


def sign(tx, index, previous, key):
    digest = hash256(preimage_forkid(tx, index, previous.value, previous.script, FLAG))
    return key.sign_digest_deterministic(digest, hashfunc=sha256, sigencode=sigencode_der_canonize) + bytes([FLAG])


def qty_bytes(qty):
    return qty.to_bytes(8, "little")


def partial_output(sats, tag, width, tail):
    metadata_length = len(tag) + width
    lock_length = 1 + metadata_length + 1 + len(tail)
    return (sats.to_bytes(8, "little") + compact(lock_length) + bytes([metadata_length]) + tag,
            asm("OP_DROP") + tail)


def receipt_parts(holder, quantity):
    pre, post = partial_output(RECEIPT_SATS, RECEIPT_TAG, 44, p2pk(holder))
    return pre, qty_bytes(quantity) + post


def commitment(b, offset):
    b.op("OP_HASH256", 1)
    b.emit(check_field(offset), 1, 0)


def prep_lock(issuer, holder, quantity):
    b = Stack(["issuer_sig", "token"])
    b.emit(begin((2,)), 0, 0)
    b.get("token")
    b.size_eq(36)
    b.push(LOCKTIME)
    b.emit(check_field(LOCKTIME_OFFSET, 4), 1, 0)
    pre, post = receipt_parts(holder, quantity)
    b.gather(pre, "token", post)
    commitment(b, OUTPUTS_HASH)
    b.drop()
    b.emit(authorize(pub(issuer)), 1, 0)
    b.emit(finish(), 0, 1)
    return bytes(b.code)


def token_custody(holder, quantity, verifier):
    b = Stack(["owner_sig", "prevouts"])
    b.emit(push(TOKEN_TAG + qty_bytes(quantity)) + asm("OP_DROP") + begin((2,)), 0, 0)
    b.get("prevouts")
    b.size_eq(6 * 36)
    b.get("prevouts")
    commitment(b, PREVOUTS_HASH)
    b.equal(("prevouts", 2 * 36, 36), verifier)
    b.drop()
    b.emit(authorize(pub(holder)), 1, 0)
    b.emit(finish(), 0, 1)
    return bytes(b.code)


def rebuild_receipt_outpoint(b, label, gate, holder, quantity):
    # A and B each have one known gate vin and one receipt vout. The original
    # unlock is an opaque field; encode its canonical CompactSize in Script.
    unlock = f"unlock_{label}"
    token = f"token_{label}"
    b.get(unlock)
    b.emit(asm("OP_SIZE OP_NIP OP_DUP") + push(b"\xfd\x00") + asm("OP_BIN2NUM")
           + push(b"\x00\x80\x00") + asm("OP_BIN2NUM OP_WITHIN OP_VERIFY"), 1, 1)
    b.num(2)
    b.op("OP_NUM2BIN", 2)
    b.bind(f"size_{label}")
    pre, post = receipt_parts(holder, quantity)
    b.gather(VERSION + b"\x01" + gate + b"\xfd", f"size_{label}", unlock,
             SEQUENCE + b"\x01" + pre, token, post + LOCKTIME)
    b.op("OP_HASH256", 1)
    b.push(bytes(4))
    b.op("OP_CAT", 2)
    b.bind(f"receipt_{label}")


def compile_conservation():
    source = WORKSPACE / "spv-token-flexible-parallel/c/conserve.fth"
    words = SourceCompiler(source.read_text(), source_path=source).words
    return compile_word(words["conserve-four"], "stack", spend_entry=True).script


def settlement_lock(gates, holder, fee_source, conservation):
    b = Stack(["token_a", "token_b", "unlock_a", "unlock_b", "pay_a", "pay_b", "change"])
    b.emit(begin((2,)), 0, 0)
    for item, width in (("token_a", 36), ("token_b", 36), ("pay_a", 8), ("pay_b", 8)):
        b.get(item)
        b.size_eq(width)
    b.get("token_a")
    b.get("token_b")
    b.emit(asm("OP_EQUAL OP_NOT OP_VERIFY"), 2, 0)
    for label, gate, quantity in zip(("a", "b"), gates, (40, 60), strict=True):
        rebuild_receipt_outpoint(b, label, gate, holder, quantity)
    b.emit(copy_preimage() + field(CURRENT_OUTPOINT, 36))
    b.bind("actual_v")
    b.gather("token_a", "receipt_a", "actual_v", "receipt_b", "token_b", fee_source)
    commitment(b, PREVOUTS_HASH)
    b.push(hash256(SEQUENCE * 6))
    b.emit(check_field(36), 1, 0)
    b.push(LOCKTIME)
    b.emit(check_field(LOCKTIME_OFFSET, 4), 1, 0)

    change_record = Output(CHANGE, p2pk(holder)).serialize()
    b.get("change")
    b.emit(asm("OP_DUP OP_SIZE OP_NIP OP_0NOTEQUAL OP_IF") + push(change_record)
           + asm("OP_EQUALVERIFY OP_ELSE OP_DROP OP_ENDIF"), 1, 0)
    pre, post = partial_output(TOKEN_SATS, TOKEN_TAG, 8, p2pk(holder))
    b.gather(pre, "pay_a", post, "change", pre, "pay_b", post)
    commitment(b, OUTPUTS_HASH)

    b.num(2)
    b.num(2)
    for pair in ((40, 60), ("pay_a", "pay_b")):
        for value in pair:
            if isinstance(value, int):
                b.num(value)
            else:
                b.gather(value, b"\0")
                b.op("OP_BIN2NUM", 1)
        b.num(0)
        b.num(0)
    b.emit(conservation, 10, 1)
    b.op("OP_VERIFY", 1, 0)
    while b.stack:
        b.drop()
    b.emit(finish(), 0, 1)
    return bytes(b.code)


def seed(label, *outputs):
    # Synthetic trusted fixture origins. The run validates A, B and S spends.
    return Transaction((Input(sha256(label.encode()).digest(), 0, b"\x51"),), outputs)


def reference(tx, index=0):
    return Input(tx.txid_wire(), index)


def pack(*parts):
    return b"".join(map(push, parts))


def run_vm(tx, parents, height):
    start = perf_counter()
    validate_at_heights(tx, parents, spend_height=height, activation_height=2,
                        utxo_heights=[height - 1] * len(parents))
    return {"txid": tx.txid(), "bytes": len(tx.serialize()), "vin": len(tx.inputs), "vout": len(tx.outputs),
            "verify_ms": round((perf_counter() - start) * 1000, 3)}


def main(seed_transaction=seed, check_spend=None, mine_change=True):
    assert chain_metadata()["commit"] == CONTEXT_PIN
    issuer, holder = (SigningKey.generate(curve=SECP256k1) for _ in range(2))
    coupon_locks = [prep_lock(issuer, holder, quantity) for quantity in (40, 60)]
    coupons = seed_transaction("coupon seed", *(Output(1_200, lock) for lock in coupon_locks))
    gates = [reference(coupons, n).outpoint() for n in (0, 1)]
    fee = seed_transaction("fee seed", Output(4_200, p2pk(holder)))
    conserve = compile_conservation()
    lock = settlement_lock(gates, holder, reference(fee).outpoint(), conserve)
    fund_v = seed_transaction("verifier seed", Output(1_200, lock))
    expected_v = reference(fund_v).outpoint()
    tokens = [seed_transaction(f"token seed {q}", Output(TOKEN_SATS, token_custody(holder, q, expected_v)))
              for q in (40, 60)]
    token_points = [reference(t).outpoint() for t in tokens]
    completed = []
    receipts = []
    for index, (qty, point) in enumerate(zip((40, 60), token_points, strict=True)):
        script = push(RECEIPT_TAG + point + qty_bytes(qty)) + asm("OP_DROP") + p2pk(holder)
        candidate = Transaction((reference(coupons, index),), (Output(RECEIPT_SATS, script),))
        prev = coupons.outputs[index]
        signed = candidate.with_script(0, pack(sign(candidate, 0, prev, issuer), point,
                                              preimage_forkid(candidate, 0, prev.value, BINDING_CODE, FLAG)))
        report = run_vm(signed, [coupons], 10)
        if check_spend is not None:
            report["regtest"] = check_spend(signed, [coupons], mine=True)
        completed.append(report)
        receipts.append(signed)

    parents = (tokens[0], receipts[0], fund_v, receipts[1], tokens[1], fee)
    locks = [parent.outputs[0] for parent in parents]
    rows = []
    for change in (not mine_change, mine_change):
        outputs = [Output(TOKEN_SATS, push(TOKEN_TAG + qty_bytes(qty)) + asm("OP_DROP") + p2pk(holder))
                   for qty in (25, 75)]
        if change:
            outputs.insert(1, Output(CHANGE, p2pk(holder)))
        unsigned = Transaction(tuple(map(reference, parents)), tuple(outputs))
        prevouts = b"".join(vin.outpoint() for vin in unsigned.inputs)
        preimages = [preimage_forkid(unsigned, index, prev.value, BINDING_CODE, FLAG)
                      for index, prev in enumerate(locks)]
        payload = (*token_points, *(parent.inputs[0].script for parent in receipts), qty_bytes(25), qty_bytes(75),
                   outputs[1].serialize() if change else b"")
        signed = unsigned
        for index, prev in enumerate(locks):
            if index == 2:
                witness = pack(*payload, preimages[index])
            else:
                signature = sign(unsigned, index, prev, holder)
                witness = pack(signature, prevouts, preimages[index]) if index in (0, 4) else push(signature)
            signed = signed.with_script(index, witness)
        result = run_vm(signed, parents, 11)
        if check_spend is not None:
            result["regtest"] = check_spend(signed, parents, mine=(change == mine_change))
        # These exercise only the V predicate with the authentic S preimage held
        # fixed. No negative transaction is constructed or signed.
        predicate = lock.removesuffix(finish()) + asm("OP_FROMALTSTACK OP_DROP OP_1")
        def passes(parts, preimage=preimages[2]):
            vm = Context(script=Script(pack(*parts, preimage)), lock_script=Script(predicate), tx_version=2)
            return vm.evaluate(quiet=True)

        assert passes(payload)
        for name, index, value in (("wrong_token_binding", 0, token_points[1]),
                                   ("different_receipt_opening", 2, receipts[1].inputs[0].script),
                                   ("different_output_amount", 5, qty_bytes(76)),
                                   ("different_change", 6, b"" if change else Output(CHANGE, p2pk(holder)).serialize())):
            wrong = tuple(value if i == index else part for i, part in enumerate(payload))
            assert not passes(wrong), name
        # Exercise conservation independently: the certified prefix sees a
        # commitment to the inert descriptor with one additional token unit.
        inflated = list(outputs)
        inflated[-1] = Output(TOKEN_SATS, push(TOKEN_TAG + qty_bytes(76)) + asm("OP_DROP") + p2pk(holder))
        inert_hash = hash256(b"".join(item.serialize() for item in inflated))
        preimage = preimages[2]
        inert_preimage = preimage[:OUTPUTS_HASH] + inert_hash + preimage[OUTPUTS_HASH+32:]
        inert_body = (*payload[:5], qty_bytes(76), payload[6])
        assert not passes(inert_body, inert_preimage), "matched layout but violated Forth sum"
        result.update({"change": change, "verifier_unlock_bytes": len(signed.inputs[2].script),
                       "inert_rejections": 5})
        rows.append(result)
    scope = "offline VM" if check_spend is None else "offline VM plus fresh peerless regtest"
    return {"scope": scope + ", ephemeral fixture issuer attestation, no recursive proof",
            "chain_gang": CONTEXT_PIN, "prep_locks_bytes": list(map(len, coupon_locks)),
            "settlement_lock_bytes": len(lock), "conservation_bytes": len(conserve),
            "token_custody_lock_bytes": [len(p.outputs[0].script) for p in tokens],
            "receipt_lock_bytes": [len(p.outputs[0].script) for p in receipts],
            "prepare": completed, "settle_alternatives": rows}


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
