#!/usr/bin/env python3
"""Execute H1 E02 on BSV with a permissionless fixed-output covenant."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from secrets import randbelow
import struct

from cryptography.hazmat.primitives.asymmetric import ec

from dleq_spend import (
    AS_UNSIGNED, CAT, CHECKSIGVERIFY, DROP, DUP, ENDIF, G, GT, IF, MOD, MUL, NIP,
    NUM2BIN, NUMEQUALVERIFY, ONE, P, Q, ROT, SHA256, SIZE, ZERO,
    exp_mod, integer, pick, push, scalar_bytes, unsigned_value,
)
from e02_cashflow import totals
from setup_race import (
    ORDER, SATOSHIS, Spend, address, check, h256, isolated_node, p2pkh, pubkey, signature, sized,
)

SWAP, SPLIT, ADD, SUB = b"\x7c", b"\x7f", b"\x93", b"\x94"
OP_0NOTEQUAL, HASH256, EQUALVERIFY = b"\x92", b"\xaa", b"\x88"
CODESEPARATOR = b"\xab"
GENERATOR_X = bytes.fromhex("79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
GENERATOR_KEY = b"\x02" + GENERATOR_X
SIGHASH = 0x41
SEQUENCE = 0xFFFFFFFE


def reverse_at_most_32():
    # [remaining] -> [accumulator, remaining]; prepend one byte at a time.
    step = SIZE + OP_0NOTEQUAL + IF + ONE + SPLIT + ROT + ROT + SWAP + CAT + SWAP + ENDIF
    return ZERO + SWAP + step * 32 + DROP


def public_checksig():
    """Script creates an ECDSA signature for the supplied digest with public d=k=1."""
    scalar = (HASH256 + reverse_at_most_32() + AS_UNSIGNED +
              integer(int.from_bytes(GENERATOR_X, "big")) + ADD + integer(ORDER) + MOD +
              DUP + integer(ORDER // 2) + GT + IF + integer(ORDER) + SWAP + SUB + ENDIF)
    # Low-S ScriptNum contains the required sign padding for a DER INTEGER.
    # Reverse its little-endian bytes, then build the variable-length DER sequence.
    encode_s = reverse_at_most_32() + SIZE + ONE + NUM2BIN + push(b"\x02") + SWAP + CAT + SWAP + CAT
    encode_sequence = (SIZE + integer(34) + ADD + ONE + NUM2BIN + push(b"\x30") + SWAP + CAT +
                       push(b"\x02\x20" + GENERATOR_X) + CAT + SWAP + CAT)
    return scalar + encode_s + encode_sequence + push(bytes([SIGHASH])) + CAT + push(GENERATOR_KEY) + CHECKSIGVERIFY


def output_bytes(outputs):
    return b"".join(struct.pack("<Q", value) + sized(script) for value, script in outputs)


def template_guard(locked_value, outputs, locktime):
    tail = (struct.pack("<QI", locked_value, SEQUENCE) + h256(output_bytes(outputs)) +
            struct.pack("<II", locktime, SIGHASH))
    # Duplicate preimage and compare its authenticated final 52 bytes. The
    # final verification always validates the *supplied* preimage against consensus.
    return (DUP + SIZE + integer(len(tail)) + SUB + SPLIT + NIP + push(tail) +
            EQUALVERIFY + public_checksig() + ONE)


def share_context(label, r, s, y, slot):
    return sha256(b"poker-dleq-share-witness-v1\0" + label + bytes([slot]) +
                  b"".join(map(scalar_bytes, (G, r, s, y)))).digest()


def share_witness(context, r, secret):
    d = pow(r, secret, P)
    square_root = pow(d, (P + 1) // 4, P)
    square_root = min(square_root, P - square_root)
    nonce = randbelow(Q - 1) + 1
    a, b = pow(G, nonce, P), pow(r, nonce, P)
    e = int.from_bytes(sha256(context + b"".join(map(scalar_bytes, (d, a, b)))).digest(), "little")
    return d, square_root, a, b, (nonce + e * secret) % Q, e


def share_verifier(context, r, y):
    # Each group of five unlock pushes is [D, sqrt(D), A, B, z].
    # Process one group and leave prior stack elements intact.
    code = integer(P)
    for upper, lower in ((P, 1), (Q + 1, 0), (P, 1), (P, 1), (Q, 0)):
        code += unsigned_value(5, upper, lower)
    # For the safe prime, the subgroup of order q is the quadratic residues.
    # Prove D's membership via its canonical lower square root.
    code += pick(3) + DUP + MUL + pick(6) + MOD + pick(5) + NUMEQUALVERIFY
    code += (push(context) + pick(11) + CAT + pick(9) + CAT + pick(8) + CAT +
             SHA256 + AS_UNSIGNED)
    # G^z = A Y^e (mod p)
    code += integer(G) + pick(2) + exp_mod(Q.bit_length(), 8)
    code += integer(y) + pick(2) + exp_mod(256, 9)
    code += pick(5) + MUL + pick(8) + MOD + NUMEQUALVERIFY
    # R^z = B D^e (mod p). D exists only in the unlocking witness.
    code += integer(r) + pick(2) + exp_mod(Q.bit_length(), 8)
    code += pick(6) + pick(2) + exp_mod(256, 9)
    code += pick(4) + MUL + pick(8) + MOD + NUMEQUALVERIFY
    return code + DROP * 12


def locking_script(event, guard, proof=b""):
    event_check = SHA256 + push(sha256(event).digest()) + EQUALVERIFY
    return event_check + proof + CODESEPARATOR + guard


def preimage(spend):
    previous, sequence, outputs = spend.components()
    raw = (struct.pack("<I", 2) + h256(previous) + h256(sequence) + previous +
           sized(spend.locking) + struct.pack("<Q", spend.amount) + sequence +
           h256(outputs) + struct.pack("<II", spend.locktime, SIGHASH))
    check(h256(raw) == spend.digest(), "sighash preimage disagrees with reference serialization")
    return raw


def witness(spend, event, proof=b"", claimed=None):
    return push(preimage(spend) if claimed is None else claimed) + proof + push(event)


def run(rpc, node, trace, *, late_parent):
    check(trace["profile"] == "public-cards-v1" and trace["hand"] == "e02", "expected E02 replay")
    fold, default = trace["steps"][3:]
    check(totals(fold) == [48_000, 0, 0] and totals(default) == [0, 40_000, 62_000], "E02 totals")
    fold_event = bytes.fromhex(fold["event_hex"])
    default_event = bytes.fromhex(default["event_hex"])
    initial_value, live_value = 150_000, 102_000

    mint = ec.generate_private_key(ec.SECP256K1())
    # Keep only payout scripts. No player's signing key is used for either spend.
    payees = [p2pkh(ec.generate_private_key(ec.SECP256K1())) for _ in range(3)]
    default_outputs = ((40_000, payees[1]), (62_000, payees[2]))
    default_guard = template_guard(live_value, default_outputs, 105)
    default_lock = locking_script(default_event, default_guard)
    fold_outputs = ((48_000, payees[0]), (live_value, default_lock))
    fold_guard = template_guard(initial_value, fold_outputs, 0)

    slots = json.loads(fold_event)[4]["slots"]
    check(slots == [7, 8, 9, 11, 13], "expected E02 preflop board slots")
    keys = [randbelow(Q - 1) + 1 for _ in range(3)]
    joint_key = pow(G, sum(keys) % Q, P)
    y = pow(G, keys[0], P)
    deck = []
    for card in range(52):
        randomness = randbelow(Q - 1) + 1
        deck.append((pow(G, randomness, P), pow(G, card + 1, P) * pow(joint_key, randomness, P) % P))
    deck_hash = sha256(b"".join(scalar_bytes(value) for ciphertext in deck for value in ciphertext)).digest()
    label = sha256(sha256(fold_event).digest() + deck_hash).digest()
    checks, proofs, share_vectors = [], [], []
    for slot in slots:
        r, s = deck[slot]
        context = share_context(label, r, s, y, slot)
        d, root, a, b, z, e = share_witness(context, r, keys[0])
        check(pow(root, 2, P) == d and pow(G, z, P) == a * pow(y, e, P) % P
              and pow(r, z, P) == b * pow(d, e, P) % P, "independent proof arithmetic failed")
        share_vectors.append({
            "slot": slot, "context_sha256": context.hex(),
            "public_values_le": {name: scalar_bytes(value).hex() for name, value in
                                 (("r", r), ("s", s), ("y", y), ("d", d), ("root", root),
                                  ("a", a), ("b", b), ("z", z))},
        })
        proofs.append(b"".join(push(scalar_bytes(value)) for value in (d, root, a, b, z)))
        checks.append(share_verifier(context, r, y))
    del keys
    # Put the first fixed slot on the top. The final verifier receives the last.
    ordered_proof = b"".join(reversed(proofs))
    # Replace the final slot with an otherwise valid first-slot proof.
    wrong_final_slot = proofs[0] + b"".join(reversed(proofs[:-1]))
    fold_lock = locking_script(fold_event, fold_guard, b"".join(checks))
    for vector in share_vectors:
        share = bytes.fromhex(vector["public_values_le"]["d"])
        check(share not in fold_lock and share in ordered_proof, "share must appear only on release")

    miner = address(mint)
    first = rpc("generatetoaddress", 101, miner)[0]
    coinbase = rpc("getrawtransaction", rpc("getblock", first, 1)["tx"][0], 1)
    amount = int(coinbase["vout"][0]["value"] * SATOSHIS)
    fund = Spend(coinbase["txid"], 0, amount, p2pkh(mint),
                 ((initial_value, fold_lock), (amount - initial_value - 200_000, p2pkh(mint))))
    fund_unlock = signature(mint, fund.digest()) + sized(pubkey(mint))
    del mint
    cases = {}

    def submit(label, candidate, expected_error=None):
        reply = rpc("sendrawtransaction", raw=candidate["raw"], observe=True)
        cases[label] = {**candidate, **reply, "submission_height": rpc("getblockcount")}
        if expected_error is not None:
            check(not reply["rpc_ok"] and expected_error in reply["response"], (label, reply))
        else:
            check(reply["rpc_ok"] and reply["response"] == candidate["txid"], (label, reply))

    def mine():
        return rpc("getblock", rpc("generatetoaddress", 1, miner)[0], 1)

    def confirm(label, outputs, block):
        entry = cases[label]
        check(entry["txid"] in block["tx"], (label, "not mined"))
        tx = rpc("getrawtransaction", entry["txid"], 1)
        actual = [(int(item["value"] * SATOSHIS), item["scriptPubKey"]["hex"]) for item in tx["vout"]]
        check(actual == [(value, script.hex()) for value, script in outputs], (label, "wrong actual outputs"))
        entry.update(height=block["height"], block=block["hash"], merkle_root=block["merkleroot"], outputs=actual)

    fund_entry = fund.entry(fund_unlock)
    submit("fund", fund_entry)
    confirm("fund", fund.outputs, mine())
    # For BIP143 scriptCode begins just after the last executed CODESEPARATOR.
    fold_tx = Spend(fund_entry["txid"], 0, initial_value, fold_guard, fold_outputs, 0, SEQUENCE)
    changed_successor = Spend(fund_entry["txid"], 0, initial_value, fold_guard,
                              ((48_000, payees[0]), (live_value, p2pkh(ec.generate_private_key(ec.SECP256K1())))),
                              0, SEQUENCE)
    if late_parent:
        rpc("generatetoaddress", 105 - rpc("getblockcount"), miner)
    else:
        submit("fold_with_wrong_final_slot",
               fold_tx.entry(witness(fold_tx, fold_event, wrong_final_slot)), "OP_NUMEQUALVERIFY")
        submit("fold_with_changed_successor",
               changed_successor.entry(witness(changed_successor, fold_event, ordered_proof)), "OP_EQUALVERIFY")
        submit("fold_with_forged_preimage",
               changed_successor.entry(witness(changed_successor, fold_event, ordered_proof, claimed=preimage(fold_tx))),
               "OP_CHECKSIGVERIFY")
    fold_entry = fold_tx.entry(witness(fold_tx, fold_event, ordered_proof))
    submit("fold", fold_entry)

    default_args = (fold_entry["txid"], 1, live_value, default_guard)
    default_tx = Spend(*default_args, default_outputs, 105, SEQUENCE)
    ending = default_tx.entry(witness(default_tx, default_event))
    if late_parent:
        submit("default", ending)
        shared_block = mine()
        confirm("fold", fold_outputs, shared_block)
        confirm("default", default_outputs, shared_block)
    else:
        confirm("fold", fold_outputs, mine())
        rpc("generatetoaddress", 2, miner)
        wrong_payee = Spend(*default_args, ((40_000, payees[1]), (62_000, payees[0])), 105, SEQUENCE)
        changed_locktime = Spend(*default_args, default_outputs, 104, SEQUENCE)
        final_sequence = Spend(*default_args, default_outputs, 105, 0xFFFFFFFF)
        for label, candidate in (("changed_payee", wrong_payee), ("wrong_locktime", changed_locktime),
                                 ("final_sequence", final_sequence)):
            submit(label, candidate.entry(witness(candidate, default_event)), "OP_EQUALVERIFY")
        submit("default_with_forged_preimage",
               wrong_payee.entry(witness(wrong_payee, default_event, claimed=preimage(default_tx))),
               "OP_CHECKSIGVERIFY")
        submit("default", ending)
        confirm("default", default_outputs, mine())
    check(int(rpc("gettxout", fold_entry["txid"], 0, "false")["value"] * SATOSHIS) == 48_000,
          "default must leave fold payment intact")

    return {
        "node": node, "profile": "poker-e02-pushtx-dleq-fixed-outputs-v1",
        "fixture_terminal_hash": default["state_hash"],
        "locks": {
            "fold": {"sha256": sha256(fold_lock).hexdigest(), "bytes": len(fold_lock),
                     "authenticated_script_code_bytes": len(fold_guard)},
            "default": {"sha256": sha256(default_lock).hexdigest(), "bytes": len(default_lock),
                        "authenticated_script_code_bytes": len(default_guard)},
        },
        "coinbase": {"raw": coinbase["hex"], "txid": coinbase["txid"], "block": first},
        "fixture_events_hex": [fold_event.hex(), default_event.hex()],
        "late_parent": late_parent,
        "dleq": {"final_deck_sha256": deck_hash.hex(), "proof_bytes": len(ordered_proof),
                 "encrypted_deck_le": [[scalar_bytes(value).hex() for value in card] for card in deck],
                 "vectors": share_vectors},
        "fees_satoshis": {"fund": 200_000, "fold": 0, "default": 0},
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--late-parent", action="store_true")
    args = parser.parse_args()
    replay_bytes = args.replay.read_bytes()
    with isolated_node("-minrelaytxfee=0", "-minminingtxfee=0") as (rpc, node):
        evidence = run(rpc, node, json.loads(replay_bytes), late_parent=args.late_parent)
    evidence["replay_file_sha256"] = sha256(replay_bytes).hexdigest()
    directory = Path(__file__).parent
    evidence["source_sha256"] = {name: sha256((directory / name).read_bytes()).hexdigest() for name in
                                ("e02_covenant.py", "dleq_spend.py", "e02_cashflow.py", "setup_race.py")}
    with args.evidence.open("x") as output:
        json.dump(evidence, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
