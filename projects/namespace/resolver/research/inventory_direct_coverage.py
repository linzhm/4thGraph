"""List missing preflight bodies in the two fixed #426/#427 exports. No timing verdict."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

RECEIPT = "d6f4794ccd7c73a780090083ac8450a01146d80a6d4f44d61b4b4d75dfb658ff"
MATRIX = "2b035b3f5585faa24dda3b72c7ca7b67986ea5b7c0992feb669427f05eb82573"


def pinned(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"unexpected archive digest for {path.name}")
    return json.loads(data)


def block_id(header):
    raw = bytes.fromhex(header)
    if len(raw) != 80:
        raise ValueError("expected an 80-byte header")
    return sha256(sha256(raw).digest()).digest()[::-1].hex()


def inventory(single, matrix):
    receipt = pinned(single / "receipt.json", RECEIPT)
    evidence = pinned(single / "evidence.json", receipt["evidence"]["sha256"])
    retained = {block_id(b["header_hex"]) for b in evidence["blocks"]}
    start = evidence["views"]["settlement"]["height"] - evidence["checkpoint"]["height"] - 1
    if retained != {block_id(h) for h in evidence["headers"][start:]} or len(retained) != 21:
        raise ValueError("expected #426 settlement through expiry")
    rows = []
    for trial in pinned(matrix / "matrix.json", MATRIX)["trials"]:
        n = trial["participants"]
        directory = matrix / str(n)
        corpus = trial["corpus"]
        view = pinned(directory / "view.json", corpus["view.json"]["sha256"])
        coverage = pinned(directory / "coverage.json", corpus["coverage.json"]["sha256"])
        quote, settle = trial["confirmed"][-2:]
        if [block_id(b["header_hex"]) for b in coverage] != [settle["block"]]:
            raise ValueError("unexpected #427 coverage")
        retained.add(settle["block"])
        parent = view["checkpoint"]["block_hash"]
        for height, header in enumerate(view["headers"], view["checkpoint"]["height"] + 1):
            if bytes.fromhex(header)[4:36][::-1].hex() != parent:
                raise ValueError("disconnected headers")
            parent = block_id(header)
            if height == quote["height"] and parent != quote["block"]:
                raise ValueError("quote block differs")
            if quote["height"] <= height < settle["height"]:
                rows.append((n, height, parent, view["transaction_counts"][parent]))
        if parent != settle["block"]:
            raise ValueError("settlement block differs")
    return [row for row in rows if row[2] not in retained]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("single", type=Path, help="#426 receipt and evidence directory")
    parser.add_argument("matrix", type=Path, help="#427 directory containing matrix.json")
    args = parser.parse_args()
    rows = inventory(args.single, args.matrix)
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("participants", "height", "block_hash", "transaction_count"))
    writer.writerows(rows)
