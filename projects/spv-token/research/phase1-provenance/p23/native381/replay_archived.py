"""Replay the two receiver-approved P23 test payments from a clean project checkout."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
VERSION = HERE.parents[1] / "versions/lab-v1"
ARCHIVE = VERSION / "p23/native381"
REGISTRY = ARCHIVE / "approved-receivers.json"
KNOWN = {"merge": "merge-1", "next": "next-0"}


def run(args):
    cases = args.cases or list(KNOWN)
    if not REGISTRY.is_file():
        raise ValueError("approved P23 receiver registry is pending a genuine merged payment")
    profile = json.loads(REGISTRY.read_text())
    if args.list:
        for stage in KNOWN:
            if stage in profile:
                print(f"{stage}  {KNOWN[stage]}  {profile[stage]['key_source']}")
        return
    missing = [name for name in cases if name not in profile]
    if missing:
        raise ValueError("receiver has no approved payment key for " + ", ".join(missing))
    with TemporaryDirectory(prefix="p23-archived-") as tmp:
        binary = args.verifier.resolve() if args.verifier else Path(tmp) / "p23-verifier"
        if not args.verifier:
            subprocess.run([sys.executable, HERE / "run.py", "build-verifier", "--go", args.go, "--out", tmp],
                           check=True)
        for stage in cases:
            row = profile[stage]
            # The program pin and expected output come from the receiver's
            # pre-approved test profile. No issuance report or proof public bytes are read.
            process = subprocess.run(
                [sys.executable, HERE / "cold_replay.py", "--verifier", binary,
                 "--proof", ARCHIVE / row["proof"], "--opening", ARCHIVE / row["opening"],
                 "--vk", ARCHIVE / row["vk"], "--vk-sha256", row["approved_vk_sha256"],
                 "--claim", VERSION / "payment-requests.json", "--request", KNOWN[stage],
                 "--samples", str(args.samples)], check=True, capture_output=True, text=True)
            print(json.dumps({"case": stage, "key_source": row["key_source"], **json.loads(process.stdout)},
                             separators=(",", ":")), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cases", nargs="*", help="merge and/or next (default both)")
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--list", action="store_true", help="print approved receipt cases")
    ap.add_argument("--verifier", type=Path, help="trusted, prebuilt P23 receiver")
    ap.add_argument("--go", default="go")
    args = ap.parse_args()
    if set(args.cases) - KNOWN.keys():
        ap.error("choose merge or next")
    if args.samples < 1 or args.samples > 100:
        ap.error("samples must be in [1,100]")
    try:
        run(args)
    except subprocess.CalledProcessError as e:
        ap.exit(1, (e.stderr or str(e)).strip() + "\n")
    except (OSError, ValueError, KeyError) as e:
        ap.exit(1, str(e) + "\n")
