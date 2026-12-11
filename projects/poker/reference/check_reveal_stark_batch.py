"""Rebuild RV32IM batch inputs and check exact statements, counterexamples and receipts."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from check_reveal_script import FIELD, ORDER, affine
from check_reveal_stark import HEADER, SHARE, check
from check_reveal_stark_proofs import NEGATIVES, POSITIVES, proof_controls, run

SEATS = 6
END = HEADER + SEATS * SHARE + 1


def statement(request):
    bundle = request[HEADER:END]
    return request[:HEADER] + bundle[-1:] + sha256(bundle).digest()


def with_coordinates(raw, cards, canonical_card):
    coordinates = [raw[101:134], raw[134:167], cards[33 * canonical_card:33 * (canonical_card + 1)]]
    coordinates.extend(raw[167 + 33 * seat:200 + 33 * seat] for seat in range(SEATS))
    return raw + b"".join(affine(point)[1].to_bytes(32, "little") for point in coordinates)


def opposed_responses(raw):
    # Original challenges omit z. +1 and -1 add opposite G and C1 residues
    # across the two seats. Equal-weight batching would accept this invalid bundle.
    changed = bytearray(raw)
    for seat, delta in ((1, 1), (4, -1)):
        start = HEADER + seat * SHARE + 99
        end = start + 32
        value = (int.from_bytes(changed[start:end], "little") + delta) % ORDER
        changed[start:end] = value.to_bytes(32, "little")
    return bytes(changed)


def change_coordinate(raw, name):
    y = int.from_bytes(raw[END:END + 32], "little")
    changed = {"wrong-c1-advice": y ^ 1, "opposite-c1-sign": FIELD - y, "noncanonical-c1-y": FIELD}
    return raw[:END] + changed[name].to_bytes(32, "little") + raw[END + 32:]


def fixture_paths(directory, name):
    return tuple(directory / f"{name}.{suffix}" for suffix in ("reveal", "statement"))


def make_fixtures(source, out):
    archived = (source / "archived.reveal").read_bytes()
    cards = (source / "canonical-cards.bin").read_bytes()
    out.mkdir(parents=True, exist_ok=True)
    for name in (*POSITIVES, *NEGATIVES):
        request, public = fixture_paths(source, name)
        raw = request.read_bytes()
        card = raw[-1] if len(raw) == END else archived[-1]
        target_request, target_public = fixture_paths(out, name)
        target_request.write_bytes(with_coordinates(raw, cards, card))
        if len(raw) == END:
            check(statement(raw) == public.read_bytes(), (name, "Forth statement differs"))
            target_public.write_bytes(public.read_bytes())
    request, public = fixture_paths(out, "opposed-responses")
    request.write_bytes(with_coordinates(opposed_responses(archived), cards, archived[-1]))
    public.write_bytes(statement(request.read_bytes()))
    request, public = fixture_paths(out, "arbitrary-output-commitment")
    raw = bytearray(fixture_paths(out, "archived")[0].read_bytes())
    raw[HEADER - 32] ^= 1
    request.write_bytes(raw)
    public.write_bytes(statement(raw))
    request, _ = fixture_paths(out, "archived")
    for name in ("wrong-c1-advice", "opposite-c1-sign", "noncanonical-c1-y"):
        target_request, target_public = fixture_paths(out, name)
        target_request.write_bytes(change_coordinate(request.read_bytes(), name))
        target_public.write_bytes(statement(target_request.read_bytes()))


def run_cases(host, program, original, out):
    positives = {}
    for name in POSITIVES:
        request, public = fixture_paths(out, name)
        run(host, "check", request, public)
        result = run(host, "execute", program, request, public)
        positives[name] = {
            "user_cycles": int(result["cycles"]), "segments": int(result["segments"]),
            "statement_sha256": sha256(public.read_bytes()).hexdigest(),
        }
    rejected = dict(NEGATIVES)
    for name in ("other-slot", "repeated-seat"):
        rejected[name] = "claimed card does not open ciphertext"
    for name in ("changed-response", "opposed-responses"):
        rejected[name] = "invalid batched DLEQ equations"
    for name in ("wrong-c1-advice", "opposite-c1-sign", "noncanonical-c1-y"):
        rejected[name] = "invalid c1"
    for name, error in rejected.items():
        request, public = fixture_paths(out, name)
        run(host, "check", request, public, error=error)
        run(host, "execute", program, request, public, error=error)

    request, public = fixture_paths(out, "opposed-responses")
    exact_request = out / "opposed-responses-exact.reveal"
    exact_request.write_bytes(request.read_bytes()[:END])
    run(original, "check", exact_request, public, error="invalid first DLEQ equation")
    absent = out / "opposed-responses.composite"
    run(host, "prove", program, request, public, absent, "20", error=rejected["opposed-responses"])
    check(not absent.exists(), "opposed responses produced a receipt")
    run(host, "execute", program, *fixture_paths(out, "arbitrary-output-commitment"))
    return {
        "accepted": positives,
        "rejected": rejected,
        "opposed_responses_exact": "invalid first DLEQ equation",
        "opposed_responses_prove": "rejected before receipt generation",
        "fresh_execution_with_arbitrary_output_commitment": "accepted",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("program", type=Path)
    parser.add_argument("original_host", type=Path)
    parser.add_argument("source", type=Path, help="Forth-derived files from check_reveal_stark.py")
    parser.add_argument("out", type=Path)
    parser.add_argument("receipts", type=Path, nargs="*")
    args = parser.parse_args()
    make_fixtures(args.source, args.out)
    report = run_cases(args.host, args.program, args.original_host, args.out)
    report["program_sha256"] = sha256(args.program.read_bytes()).hexdigest()
    if args.receipts:
        receipts, negative = proof_controls(args.host, args.program, args.out, args.receipts)
        report.update(receipts=receipts, receipt_negative=negative)
    (args.out / "checks.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
