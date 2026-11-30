"""Replay archived cold payments using only the selected receipt, request and key."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE / "versions/lab-v1"


def replay(args):
    # These pins and payment requests belong to the receiver's test profile.
    # Never approve a new key by reading the receipt's own result or checksum.
    cases = json.loads((ARCHIVE / "approved-verifiers.json").read_text())
    if args.list:
        print("\n".join(cases))
        return
    requested = args.cases or list(cases)
    unknown = sorted(set(requested) - cases.keys())
    if unknown:
        raise ValueError(f"unknown payment cases: {', '.join(unknown)}")
    with TemporaryDirectory() as work:
        if args.verifier:
            binary = args.verifier.resolve()
        else:
            binary = Path(work) / "verifier"
            subprocess.run(["go", "build", "-mod=readonly", "-buildvcs=false",
                            "-o", binary, "."], cwd=HERE / "flat", check=True)
        for name in requested:
            case = cases[name]
            request = case["request"]
            command = [sys.executable, HERE / "flat/cold_check.py", "--verifier", binary,
                       "--route", case["route"], "--proof", ARCHIVE / case["proof"],
                       "--vk", ARCHIVE / case["vk"], "--vk-sha256", case["vk_sha256"],
                       "--claim", ARCHIVE / "payment-requests.json", "--request", request,
                       "--samples", str(args.samples)]
            if args.inclusion and "inclusion" in case:
                block = case["inclusion"]
                command.extend(["--tip", block["tip"], "--headers", ARCHIVE / block["headers"],
                                "--inclusion", ARCHIVE / block["path"]])
            result = subprocess.run(command, check=True, capture_output=True, text=True)
            print(json.dumps({"case": name, **json.loads(result.stdout)}, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*", help="archived payments, default all")
    parser.add_argument("--list", action="store_true", help="list available payment cases")
    parser.add_argument("--verifier", type=Path, help="trusted prebuilt Go executable")
    parser.add_argument("--samples", type=int, default=3, help="fresh processes per payment")
    parser.add_argument("--inclusion", action="store_true",
                        help="also check the separate paths of funded regtest payments")
    args = parser.parse_args()
    try:
        replay(args)
    except subprocess.CalledProcessError as error:
        parser.exit(1, error.stderr or str(error))
    except (ValueError, OSError) as error:
        parser.exit(1, str(error))
