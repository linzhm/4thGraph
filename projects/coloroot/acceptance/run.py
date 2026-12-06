"""Export or independently verify the Coloroot v0.1.4 five-hop receipt fixture."""

import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

# Keep the archived replay modules available to this standalone entry point.
sys.path.insert(0, str(Path(__file__).resolve().with_name("replay")))

from lineage import load_policy, verify_confirmed_receipt
from lineage_relay import anchored_headers, load_headers, plans
from lineage_risc0 import Risc0Verifier
from settlement_receipt import parse_outpoint


ARCHIVE = Path(__file__).resolve().parents[1] / "versions/v0.1.4"
PROFILE = ARCHIVE / "settlement-profile.json"
LINEAGE = ARCHIVE / "lineage-profile.json"
CASE = "hop-5-0"


def expected_receipt():
    rows = json.loads((ARCHIVE / "lineage-evidence.json").read_bytes())["steps"]
    return next(row["recipient"] for row in rows if row["case"] == CASE)


def export_fixture():
    expected = expected_receipt()
    headers = anchored_headers(ARCHIVE, load_headers(ARCHIVE / "trusted-regtest-headers.json"))
    plan = plans(ARCHIVE, load_policy(PROFILE), headers, "hop-5")[-1]
    if plan.outpoint.text() != expected["outpoint"]:
        raise ValueError("archive packet differs from the fixture's expected outpoint")
    return {
        "outpoint": expected["outpoint"],
        "profile_sha256": sha256(PROFILE.read_bytes() + LINEAGE.read_bytes()).hexdigest(),
        "packet": {
            "transaction": plan.transaction.serialize().hex(),
            "inclusion": plan.inclusion,
            "proof": lzma.decompress((ARCHIVE / f"{CASE}.lineage-receipt.bin.xz").read_bytes()).hex(),
        },
    }


def verify_fixture(packet_bytes, checkpoint_verify):
    expected = expected_receipt()
    images = json.loads(LINEAGE.read_bytes())
    headers = load_headers(ARCHIVE / "trusted-regtest-headers.json")
    packet = json.loads(packet_bytes)
    proof = bytes.fromhex(packet["proof"])
    if len(proof) != expected["proof_bytes"]:
        raise ValueError("expected a bounded Coloroot fixture proof")
    with TemporaryDirectory(prefix="colorroot-acceptance-") as directory:
        receipt = Path(directory) / "receipt.bin"
        receipt.write_bytes(proof)
        return verify_confirmed_receipt(
            raw_tx=bytes.fromhex(packet["transaction"]), expected=parse_outpoint(expected["outpoint"]),
            expected_sats=expected["colored_sats"], expected_owner=bytes.fromhex(expected["owner_key"]),
            policy=load_policy(PROFILE), evidence=packet["inclusion"], active_header=headers.get,
            proof=receipt, approved_image_id=bytes.fromhex(images["renewal_guest_image_id"]),
            approved_base_image_id=bytes.fromhex(images["guest_image_id"]),
            trusted_tip_height=max(headers), verifier=Risc0Verifier(checkpoint_verify.resolve()),
        )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="operation", required=True)
    commands.add_parser("export-receipt")
    verify = commands.add_parser("verify-receipt")
    verify.add_argument("--checkpoint-verify", type=Path, required=True)
    verify.add_argument("--packet", type=Path, required=True)
    args = cli.parse_args()
    result = export_fixture() if args.operation == "export-receipt" else verify_fixture(
        args.packet.read_bytes(), args.checkpoint_verify,
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
