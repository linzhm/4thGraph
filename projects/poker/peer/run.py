"""Launch local players with a public chain fixture and collect their public results."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from time import monotonic, sleep


HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("crypto", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("--fixture", type=Path, default=HERE / "fixtures/chain.json")
    parser.add_argument("--seats", type=int, choices=range(2, 7), default=6)
    parser.add_argument("--all-in", action="store_true", help="launch the players with the all-in strategy")
    parser.add_argument("--poker-manifest-sha256", help="require Poker v1 identity and this compiler package manifest hash")
    compilation = parser.add_mutually_exclusive_group()
    compilation.add_argument("--indexed-loop", dest="proof_compilation", action="store_const", const="--indexed-loop",
                             help="use indexed Script proof loops")
    compilation.add_argument("--compact-ranking", dest="proof_compilation", action="store_const", const="--compact-ranking",
                             help="use indexed proof loops and compact showdown rankings")
    compilation.add_argument("--compact-lanes", dest="proof_compilation", action="store_const", const="--compact-lanes",
                             help="also share card reconstruction across proof lanes")
    compilation.add_argument("--paired-windows", dest="proof_compilation", action="store_const", const="--paired-windows",
                             help="also group proof arithmetic into two-bit windows")
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    workspace.mkdir(mode=0o700, parents=True)
    (workspace / "invitations").mkdir(mode=0o700)
    player_options = []
    if args.all_in:
        player_options.append("--all-in")
    if args.proof_compilation:
        player_options.append(args.proof_compilation)
    if args.poker_manifest_sha256 is not None:
        player_options.extend(("--poker-manifest-sha256", args.poker_manifest_sha256))
    deadline = monotonic() + 240
    with ExitStack() as files:
        processes = []
        try:
            for seat in range(args.seats):
                stdout = files.enter_context((workspace / f"seat-{seat}.jsonl").open("w"))
                stderr = files.enter_context((workspace / f"seat-{seat}.err").open("w"))
                process = subprocess.Popen([sys.executable, str(HERE / "player.py"), str(seat), str(workspace),
                                            str(args.crypto.resolve()), str(args.package.resolve()), str(args.fixture.resolve()),
                                            "--seats", str(args.seats), *player_options],
                                           stdout=stdout, stderr=stderr, start_new_session=True)
                processes.append(process)
            while True:
                states = [process.poll() for process in processes]
                failures = [(seat, status) for seat, status in enumerate(states) if status not in (None, 0)]
                if failures:
                    raise RuntimeError(f"players failed {failures}, see public logs in {workspace}")
                if all(status == 0 for status in states):
                    break
                if monotonic() >= deadline:
                    raise TimeoutError(f"players did not finish, see public logs in {workspace}")
                sleep(0.05)
        finally:
            for process in processes:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
            for process in processes:
                process.wait(timeout=10)
    results = [json.loads((workspace / f"seat-{seat}/result.json").read_bytes()) for seat in range(args.seats)]
    if any(result != results[0] for result in results):
        raise RuntimeError("players reported different verified terminal results")
    summary = {"player_pids": [process.pid for process in processes], "players_agreed": len(results), **results[0]}
    (workspace / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
