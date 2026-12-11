"""Check the original #404 secp256k1 reveal proof in a separate BSV spend."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction

from check_signed_private_spends import SCRIPT_VERIFY, Receipt, SEATS, compile_forth, run_plan, source, test_key
from replay_e02_forth import PROJECT
from setup_race import check, p2pkh

PROFILE = b"poker-ziffle-secp256k1-six-v1"
FIELD = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
SCRIPT_NUMERIC = "Error evaluating the script `Numbers are not equal`"


def field_digest(domain, *fields):
    return sha256(b"".join(len(item).to_bytes(8, "big") + item for item in (PROFILE, domain, *fields))).digest()


def affine(compressed):
    x = int.from_bytes(compressed[:32], "little")
    square = (x**3 + 7) % FIELD
    y = pow(square, (FIELD + 1) // 4, FIELD)
    check(len(compressed) == 33 and compressed[32] in (0, 128) and x < FIELD and y*y % FIELD == square,
          "invalid compressed Arkworks point")
    if (y > FIELD // 2) != (compressed[32] == 128):
        y = FIELD - y
    return x, y


def witness(share):
    token = bytes.fromhex(share["token"])
    proof = bytes.fromhex(share["proof"])
    points = (token, proof[:33], proof[33:66])
    return token + proof + b"".join(affine(point)[1].to_bytes(32, "little") for point in points)


def bindings(vector, statement, *, slot_override=None, street=1, recipient=None):
    cipher = bytes.fromhex(statement["ciphertext"])
    slot = statement["slot"] if slot_override is None else slot_override
    terms, deck = bytes.fromhex(vector["terms"]), bytes.fromhex(vector["deck"])
    purpose = bytes([1, street]) if recipient is None else bytes([0, recipient])
    contexts = [field_digest(b"decryption-share", terms, deck, bytes([seat, slot]), purpose, cipher)
                for seat in range(len(vector["public_keys"]))]
    keys = [bytes.fromhex(key) for key in vector["public_keys"]]
    result = {"reveal-context": contexts[0], "reveal-board-contexts": b"".join(contexts).ljust(SEATS * 32, b"\0"),
              "reveal-board-keys": b"".join(keys).ljust(SEATS * 33, b"\0"),
              "reveal-board-keys-xy": b"".join(coord.to_bytes(32, "big") for key in keys for coord in affine(key)).ljust(SEATS * 64, b"\0"),
              "reveal-card-points": b"".join(coord.to_bytes(32, "little") for card in vector["card_encodings"]
                                               for coord in affine(bytes.fromhex(card)))}
    for name, compressed in (("key", keys[0]), ("c1", cipher[:33]), ("c2", cipher[33:])):
        x, y = affine(compressed)
        result.update({f"reveal-{name}-x": x.to_bytes(32, "big"), f"reveal-{name}-y": y.to_bytes(32, "big")})
    result.update({"reveal-key": keys[0], "reveal-c1": cipher[:33]})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    parser.add_argument("--optimize", action="store_true", help="enable the Forth Script builder optimization profile")
    parser.add_argument("--indexed-loop", action="store_true", help="select the indexed scaled point loop")
    args = parser.parse_args()
    optimize = args.optimize or args.indexed_loop

    anchor = source("public reveal transcript fixture", 6_000, b"\x51")
    vector = run_plan(args.planner.resolve(), {"fund_txid": anchor.txid(), "reveal_vectors": True,
                      "payout_scripts": [p2pkh(test_key(10 + seat)).hex() for seat in range(len(vector["public_keys"]))]})
    sample, independent, wrong_slot = vector["samples"]
    check(sample["shares"][0]["proof"] != independent["shares"][0]["proof"], "proof nonce must change")
    filename = "indexed-reveal-proof.fth" if args.indexed_loop else "reveal-proof.fth"
    stage = PROJECT / "forth" / filename
    parameters = bindings(vector, sample)
    lock = compile_forth(args.cli, stage, "reveal-lock", parameters, optimize=optimize)
    wrong_context = compile_forth(args.cli, stage, "reveal-lock", bindings(vector, sample, slot_override=14),
                                  optimize=optimize)
    card_lock = compile_forth(args.cli, stage, "reveal-card-lock", parameters, optimize=optimize)
    parent = Transaction((Input(anchor.txid_wire(), 0),), tuple(Output(2_000, script) for script in
                                                               (lock, wrong_context, card_lock)))
    receipt = Receipt(args.cli)
    receipt.check("fund-proof-locks", parent, [(anchor, 1000)], 1001)

    def replay(label, data, *, vout=0, diagnostic=None):
        spend = Transaction((Input(parent.txid_wire(), vout, push(data)),),
                            (Output(parent.outputs[vout].value, b"\x51"),))
        receipt.check(label, spend, [(parent, 1001)], 1002,
                      expected="accepted" if diagnostic is None else "rejected", diagnostic=diagnostic)

    original = witness(sample["shares"][0])
    replay("reveal/first-proof", original)
    replay("reveal/independent-proof", witness(independent["shares"][0]))
    replay("negative/real-proof-wrong-slot", witness(wrong_slot["shares"][0]), diagnostic=SCRIPT_NUMERIC)
    replay("negative/wrong-context", original, vout=1, diagnostic=SCRIPT_NUMERIC)
    replay("negative/other-seat", witness(sample["shares"][1]), diagnostic=SCRIPT_NUMERIC)
    changed_scalar = original[:99] + bytes([original[99] ^ 1]) + original[100:]
    replay("negative/changed-response", changed_scalar, diagnostic=SCRIPT_NUMERIC)
    noncanonical_scalar = original[:99] + ORDER.to_bytes(32, "little") + original[131:]
    replay("negative/noncanonical-response", noncanonical_scalar, diagnostic=SCRIPT_VERIFY)
    changed_coordinate = original[:163] + bytes([original[163] ^ 1]) + original[164:]
    replay("negative/fake-auxiliary-coordinate", changed_coordinate, diagnostic=SCRIPT_NUMERIC)
    replay("negative/truncated-proof", original[:-1], diagnostic=SCRIPT_NUMERIC)

    card = sample["card"]
    check(card == independent["card"], "independently generated proof set must open the same card")
    first_open = b"".join(map(witness, sample["shares"]))
    second_open = b"".join(map(witness, independent["shares"]))
    replay("card/first-six-proofs", first_open + bytes([card]), vout=2)
    replay("card/independent-six-proofs", second_open + bytes([card]), vout=2)
    replay("negative/wrong-card-claim", first_open + bytes([(card + 1) % 52]), vout=2, diagnostic=SCRIPT_NUMERIC)
    replay("negative/missing-seat", first_open[227:] + bytes([card]), vout=2, diagnostic=SCRIPT_NUMERIC)
    extra_seat_zero = first_open[:227] + first_open[:227] + first_open[454:]
    replay("negative/repeated-seat", extra_seat_zero + bytes([card]), vout=2, diagnostic=SCRIPT_NUMERIC)

    report = {"issue": 405, "profile": PROFILE.decode(), "statement": vector,
              "execution": "4thg build --request -; 4thg validate-spend -",
              "share_lock_sha256": sha256(lock).hexdigest(), "card_lock_sha256": sha256(card_lock).hexdigest(),
              "point_witness_bytes": len(original), "card_witness_bytes": len(first_open) + 1,
              "cases": receipt.cases, "raw_by_txid": receipt.raw}
    if optimize:
        report["script_builder_options"] = {"optimize": True}
    if args.indexed_loop:
        report["curve_loop"] = "indexed-scaled"
    args.receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(receipt.cases)} BSV cases; {len(lock)} share and {len(card_lock)} card lock bytes; "
          f"{sum(receipt.times_ms):.1f} ms CLI time")


if __name__ == "__main__":
    main()
