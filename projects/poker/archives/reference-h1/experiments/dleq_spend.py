#!/usr/bin/env python3
"""Fund and spend a fixed-statement Chaum–Pedersen verifier on SV Node regtest."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from secrets import randbelow
from time import monotonic
import struct

from cryptography.hazmat.primitives.asymmetric import ec

from setup_race import (
    SATOSHIS, Spend, address, check, isolated_node, p2pkh, pubkey, signature, sized,
)

# RFC 3526 group 14. This experiment uses its order-q subgroup.
P = int("".join("""
FFFFFFFF FFFFFFFF C90FDAA2 2168C234 C4C6628B 80DC1CD1
29024E08 8A67CC74 020BBEA6 3B139B22 514A0879 8E3404DD
EF9519B3 CD3A431B 302B0A6D F25F1437 4FE1356D 6D51C245
E485B576 625E7EC6 F44C42E9 A637ED6B 0BFF5CB6 F406B7ED
EE386BFB 5A899FA5 AE9F2411 7C4B1FE6 49286651 ECE45B3D
C2007CB8 A163BF05 98DA4836 1C55D39A 69163FA8 FD24CF5F
83655D23 DCA3AD96 1C62F356 208552BB 9ED52907 7096966D
670C354E 4ABC9804 F1746C08 CA18217C 32905E46 2E36CE3B
E39E772C 180E8603 9B2783A2 EC07A28F B5C55DF0 6F4C52C9
DE2BCBF6 95581718 3995497C EA956AE5 15D22618 98FA0510
15728E5A 8AACAA68 FFFFFFFF FFFFFFFF
""".split()), 16)
Q = (P - 1) // 2
G = 2
WIDTH = 256
LOCKED = 1_000_000
PROOF_FEE = 1_000
FUND_FEE = 500_000

# Explicit BSV opcodes used by the generated verifier.
PICK, ROLL = b"\x79", b"\x7a"
OVER, ROT, DUP, NIP, DROP = b"\x78", b"\x7b", b"\x76", b"\x77", b"\x75"
CAT, NUM2BIN, BIN2NUM, SIZE = b"\x7e", b"\x80", b"\x81", b"\x82"
MUL, DIV, MOD = b"\x95", b"\x96", b"\x97"
LT, GT, VERIFY = b"\x9f", b"\xa0", b"\x69"
NUMEQUALVERIFY, SHA256, CHECKSIGVERIFY = b"\x9d", b"\xa8", b"\xad"
IF, ENDIF = b"\x63", b"\x68"
ZERO, ONE, TWO = b"\x00", b"\x51", b"\x52"
AS_UNSIGNED = ZERO + ONE + NUM2BIN + CAT + BIN2NUM


def push(data):
    length = len(data)
    if length < 76:
        return bytes([length]) + data
    if length <= 255:
        return b"\x4c" + bytes([length]) + data
    return b"\x4d" + struct.pack("<H", length) + data


def integer(value):
    if value == 0:
        return ZERO
    if value <= 16:
        return bytes([0x50 + value])
    return push(value.to_bytes((value.bit_length() + 8) // 8, "little"))


def pick(depth):
    return DUP if depth == 0 else integer(depth) + PICK


def unsigned_value(raw_depth, maximum, minimum):
    """Copy a 256-byte witness field, decode unsigned, then verify its range."""
    return (pick(raw_depth) + SIZE + integer(WIDTH) + NUMEQUALVERIFY + AS_UNSIGNED +
            DUP + integer(maximum) + LT + VERIFY + DUP + integer(minimum) + GT + VERIFY)


def exp_mod(bits, p_depth):
    """Transform [.., p, .., base, exponent] into [.., p, .., result]."""
    # Each iteration begins [base exponent accumulator]. In IF the product
    # occupies the old accumulator slot. After ROT the square occupies base's.
    reduce = pick(p_depth + 1) + MOD
    iteration = (OVER + TWO + MOD + IF + pick(2) + MUL + reduce + ENDIF +
                 ROT + DUP + MUL + reduce + ROT + TWO + DIV + ROT)
    return ONE + iteration * bits + NIP + NIP


def scalar_bytes(value):
    return value.to_bytes(WIDTH, "little")


def statement(label, r, s, y, d, *, slot=13):
    # Scope is a fixed candidate hand/deck/slot/player/use, with two ciphertext fields.
    context = b"\x00".join([b"poker-dleq-ffdhe2048-lab-v1", b"regtest", b"hand:1",
                             b"deck:1", f"slot:{slot}".encode(), b"seat:0", b"board-reveal", label])
    return sha256(context + b"".join(map(scalar_bytes, (G, r, s, y, d)))).digest()


def lock(key, context, r, y, d):
    # Unlocking stack [sig A_raw B_raw z_raw].
    authorize = integer(3) + ROLL + push(pubkey(key)) + CHECKSIGVERIFY
    return authorize + proof_equations(context, r, y, d)


def proof_equations(context, r, y, d):
    # Consumes [A_raw B_raw z_raw] above any caller items and leaves true.
    code = integer(P)
    code += unsigned_value(3, P, 1) + unsigned_value(3, P, 1) + unsigned_value(3, Q, 0)
    # [A_raw B_raw z_raw p A B z]. Preserve decoded values and derive e.
    code += push(context) + pick(7) + CAT + pick(6) + CAT + SHA256 + AS_UNSIGNED
    # [A_raw B_raw z_raw p A B z e] -> add G^z then Y^e.
    code += integer(G) + pick(2) + exp_mod(Q.bit_length(), 6)
    code += integer(y) + pick(2) + exp_mod(256, 7)
    code += pick(5) + MUL + pick(6) + MOD + NUMEQUALVERIFY
    # Same prefix as before the first equation. Check R^z = B D^e.
    code += integer(r) + pick(2) + exp_mod(Q.bit_length(), 6)
    code += integer(d) + pick(2) + exp_mod(256, 7)
    code += pick(4) + MUL + pick(6) + MOD + NUMEQUALVERIFY
    return code + DROP * 8 + ONE


def prove(context, r, secret):
    nonce = randbelow(Q - 1) + 1
    a, b = pow(G, nonce, P), pow(r, nonce, P)
    e = int.from_bytes(sha256(context + scalar_bytes(a) + scalar_bytes(b)).digest(), "little")
    return a, b, (nonce + e * secret) % Q, e


def evidence_run(rpc, node):
    miner, authorizer, payee = [ec.generate_private_key(ec.SECP256K1()) for _ in range(3)]
    miner_address = address(miner)
    first_block = rpc("generatetoaddress", 101, miner_address)[0]

    def mine():
        block = rpc("generatetoaddress", 1, miner_address)[0]
        return rpc("getblock", block, 1)

    def submit(entry, expect=None):
        entry["submission_height"] = rpc("getblockcount")
        entry.update(rpc("sendrawtransaction", raw=entry["raw"], observe=True))
        if expect is None:
            check(entry["rpc_ok"] and entry["response"] == entry["txid"], entry["response"])
        else:
            check(not entry["rpc_ok"] and expect in entry["response"], entry["response"])
        return entry

    coinbase_id = rpc("getblock", first_block, 1)["tx"][0]
    coinbase = rpc("getrawtransaction", coinbase_id, 1)
    amount = int(coinbase["vout"][0]["value"] * SATOSHIS)
    secret = randbelow(Q - 1) + 1
    r = pow(G, 307, P)
    s = pow(G, 811, P)
    y, d = pow(G, secret, P), pow(r, secret, P)
    d_wrong = d * G % P
    contexts = [statement(b"fixed", r, ciphertext, y, share) for ciphertext, share in
                ((s, d), (pow(G, 812, P), d), (s, d_wrong))]
    scripts = [lock(authorizer, context, r, y, share)
               for context, share in zip(contexts, (d, d, d_wrong), strict=True)]
    proving_started = monotonic()
    a, b, z, e = prove(contexts[0], r, secret)
    proving_ms = round((monotonic() - proving_started) * 1000, 3)
    a2, b2, z2, _ = prove(contexts[1], r, secret)
    ab, bb, zb, eb = prove(contexts[2], r, secret)
    check(pow(G, zb, P) == ab * pow(y, eb, P) % P
          and pow(r, zb, P) != bb * pow(d_wrong, eb, P) % P,
          "independent negative must satisfy the first equation only")
    check(z > 0 and all(pow(value, Q, P) == 1 for value in (G, r, s, y, d, a, b)), "invalid fixture group values")
    check(pow(G, z, P) == a * pow(y, e, P) % P and pow(r, z, P) == b * pow(d, e, P) % P,
          "reference arithmetic rejected the proof")
    proof = b"".join(push(scalar_bytes(value)) for value in (a, b, z))

    fund = Spend(coinbase_id, 0, amount, p2pkh(miner),
                 tuple((LOCKED, script) for script in scripts) +
                 ((amount - len(scripts) * LOCKED - FUND_FEE, p2pkh(miner)),))
    funded = submit(fund.entry(signature(miner, fund.digest()) + sized(pubkey(miner))))
    funded_block = mine()
    check(funded["txid"] in funded_block["tx"], "funding was not mined")

    original = Spend(funded["txid"], 0, LOCKED, scripts[0], ((LOCKED - PROOF_FEE, p2pkh(payee)),))
    other_context = Spend(funded["txid"], 1, LOCKED, scripts[1], original.outputs)
    wrong_share = Spend(funded["txid"], 2, LOCKED, scripts[2], original.outputs)
    changed_output = Spend(funded["txid"], 0, LOCKED, scripts[0], ((LOCKED - PROOF_FEE, p2pkh(miner)),))
    sig = signature(authorizer, original.digest())
    sig_other_context = signature(authorizer, other_context.digest())
    sig_wrong_share = signature(authorizer, wrong_share.digest())
    del authorizer, secret
    wrong_proof = b"".join(push(scalar_bytes(value)) for value in (a, b, (z + 1) % Q))
    cases = {
        "changed_proof": submit(original.entry(sig + wrong_proof), "OP_NUMEQUALVERIFY"),
        "changed_ciphertext_context": submit(other_context.entry(sig_other_context + proof), "OP_NUMEQUALVERIFY"),
        "wrong_share_first_equation_valid": submit(wrong_share.entry(sig_wrong_share +
            b"".join(push(scalar_bytes(value)) for value in (ab, bb, zb))), "OP_NUMEQUALVERIFY"),
        "changed_payee": submit(changed_output.entry(sig + proof), "OP_CHECKSIGVERIFY"),
        "valid": submit(original.entry(sig + proof)),
        "valid_other_ciphertext": submit(other_context.entry(sig_other_context +
            b"".join(push(scalar_bytes(value)) for value in (a2, b2, z2)))),
    }
    block = mine()
    accepted = cases["valid"]
    check(accepted["txid"] in block["tx"], "valid proof spend was not mined")
    check(cases["valid_other_ciphertext"]["txid"] in block["tx"], "alternate ciphertext control did not mine")
    check(all(value["txid"] not in block["tx"] for value in cases.values() if not value["rpc_ok"]),
          "node mined a negative transaction")
    successor = rpc("gettxout", accepted["txid"], 0, "false")
    check(int(successor["value"] * SATOSHIS) == LOCKED - PROOF_FEE
          and successor["scriptPubKey"]["hex"] == p2pkh(payee).hex(), "wrong actual successor")
    return {
        "profile": "poker-dleq-ffdhe2048-lab-v1", "node": node,
        "statement_contexts": [context.hex() for context in contexts],
        "public_values_le": {label: scalar_bytes(value).hex() for label, value in
                             (("r", r), ("s", s), ("y", y), ("d", d), ("a", a), ("b", b), ("z", z))},
        "challenge_hex": format(e, "064x"), "proof_bytes": len(proof), "reference_proving_ms": proving_ms,
        "locks": [{"sha256": sha256(script).hexdigest(), "bytes": len(script)} for script in scripts],
        "funded": {**funded, "height": funded_block["height"], "block": funded_block["hash"],
                   "merkle_root": funded_block["merkleroot"]},
        "coinbase": {"height": 1, "block": first_block, "raw": coinbase["hex"], "txid": coinbase_id},
        "cases": cases, "confirmed": {"height": block["height"], "block": block["hash"],
                                       "merkle_root": block["merkleroot"]},
        "successor": {"satoshis": LOCKED - PROOF_FEE, "script": successor["scriptPubKey"]["hex"]},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    with isolated_node() as (rpc, node):
        result = evidence_run(rpc, node)
    result["source_sha256"] = {path.name: sha256(path.read_bytes()).hexdigest() for path in
                              (Path(__file__), Path(__file__).with_name("setup_race.py"))}
    with args.evidence.open("x") as output:
        json.dump(result, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
