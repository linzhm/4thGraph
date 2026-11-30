"""Check one payment txid against a separately selected peerless regtest chain."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

GENESIS = "0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206"
BITS = 0x207FFFFF
TARGET = 0x7FFFFF << (8 * (0x20 - 3))


def sha256d(data):
    return sha256(sha256(data).digest()).digest()


def included(txid, tip, headers, path):
    """The archived fixture blocks contain a coinbase and one payment, in that order."""
    if not headers or len(headers) % 80 or len(path) != 36:
        raise ValueError("expected 80-byte headers and a 36-byte single-sibling path")
    txid_wire = bytes.fromhex(txid)[::-1]
    if len(txid_wire) != 32 or len(bytes.fromhex(tip)) != 32:
        raise ValueError("expected 32-byte payment txid and approved tip")
    height = int.from_bytes(path[:4], "little")
    count = len(headers) // 80
    if height >= count:
        raise ValueError("inclusion height is outside selected headers")
    previous = bytes(32)
    for i in range(count):
        header = headers[80 * i:80 * (i + 1)]
        if header[4:36] != previous or int.from_bytes(header[72:76], "little") != BITS:
            raise ValueError("unexpected header link or regtest work bits")
        previous = sha256d(header)
        if int.from_bytes(previous, "little") > TARGET:
            raise ValueError("insufficient regtest proof of work")
        if i == 0 and previous[::-1].hex() != GENESIS:
            raise ValueError("wrong regtest genesis")
        if i == height:
            if sha256d(path[4:] + txid_wire) != header[36:68]:
                raise ValueError("payment txid is absent from this Merkle path")
            block = previous[::-1].hex()
    if previous[::-1].hex() != tip:
        raise ValueError("headers differ from selected regtest tip")
    return {"txid": txid, "block": block, "height": height, "selected_tip": tip,
            "confirmations": count - height, "header_bytes": len(headers),
            "inclusion_path_bytes": len(path), "current_unspent": "unknown"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--txid", required=True)
    parser.add_argument("--tip", required=True, help="independently selected regtest tip")
    parser.add_argument("--headers", type=Path, required=True)
    parser.add_argument("--path", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(included(args.txid, args.tip, args.headers.read_bytes(), args.path.read_bytes())))
    except (ValueError, OSError) as error:
        parser.exit(1, f"Inclusion rejected: {error}\n")
