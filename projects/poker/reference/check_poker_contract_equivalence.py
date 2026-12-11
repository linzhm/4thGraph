"""Compare both Poker v1 host entry points on the same independent local hands."""

import argparse
from collections import Counter
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from time import monotonic, sleep

from fourthgraph.bsv.transaction import Outpoint, Transaction


PEER = Path(__file__).resolve().parents[1] / "peer"


class ComparedHost:
    def __init__(self, legacy, strict, api):
        self.legacy = legacy
        self.strict = strict
        self.api = api
        self.table = strict.table
        self.stake = strict.stake
        self.counts = Counter()
        self.rejections = Counter()
        self.previous = None
        self.current = None
        assert strict.version == legacy.version and strict.stake == legacy.stake

    def check(self, method, *args, **kwargs):
        expected = getattr(self.legacy, method)(*args, **kwargs)
        result = getattr(self.strict, method)(*args, **kwargs)
        assert expected == result, f"different {method} results"
        self.counts[method] += 1
        return result

    def reject(self, code, method, *args, **kwargs):
        for host in (self.legacy, self.strict):
            try:
                getattr(host, method)(*args, **kwargs)
            except self.api.PokerError as error:
                assert error.code is code, (method, code, error.code, str(error))
            else:
                raise AssertionError(f"{method} accepted {code.value}")
        self.rejections[code.value] += 1

    def observe(self, transaction, outpoint):
        observed = self.check("observe", transaction, outpoint)
        self.reject(self.api.Rejection.STALE_OUTPOINT, "observe", transaction, Outpoint(outpoint.txid, 1))
        if self.current is not None:
            self.previous = self.current
        self.current = outpoint
        return observed

    def legal_actions(self, game, requested):
        legal = self.check("legal_actions", game, requested)
        if self.previous is not None:
            self.reject(self.api.Rejection.STALE_OUTPOINT, "legal_actions", game, self.previous)
        return legal

    def prepare_proofs(self, game, requested, funding):
        return self.check("prepare_proofs", game, requested, funding)

    def build_candidate(self, game, requested, action, fee, *, shares=(), proof_parent=None):
        Move, Rejection = self.api.Move, self.api.Rejection
        board = self.table.board
        if not self.counts["build_candidate"]:
            self.reject(Rejection.ILLEGAL_ACTION, "build_candidate", game, requested, replace(action, total=1), fee)
            self.reject(Rejection.EARLY_REVEAL, "build_candidate", game, requested, self.api.Action(Move.SETTLE), fee)
            self.reject(Rejection.EARLY_REVEAL, "prepare_proofs", game, requested, fee)
            cache = self.api.LocalBoardCache(self.table.hand_id, self.table.deck, 0, (bytes(131),) * len(board))
            self.reject(Rejection.EARLY_REVEAL, "release_board", game, requested, board[0].slot, cache)
        if shares:
            args = (game, requested, action, fee)
            old = self.previous or Outpoint(requested.txid, 1)
            stale = (replace(shares[0], outpoint=old), *shares[1:])
            self.reject(Rejection.STALE_OUTPOINT, "build_candidate", *args, shares=stale, proof_parent=proof_parent)
            self.reject(Rejection.INVALID_MATERIAL, "build_candidate", *args, shares=shares[:-1], proof_parent=proof_parent)
            self.reject(Rejection.INVALID_MATERIAL, "build_candidate", *args,
                        shares=(shares[0], *shares[:-1]), proof_parent=proof_parent)
        if action.move is Move.REVEAL_BOARD:
            for share in shares:
                proofs = tuple(share.proof if card.slot == share.slot else bytes(131) for card in board)
                cache = self.api.LocalBoardCache(self.table.hand_id, self.table.deck, share.seat, proofs)
                released = self.check("release_board", game, requested, share.slot, cache)
                assert released == share, "cached release differs from the player's verified public share"
        result = self.check("build_candidate", game, requested, action, fee, shares=shares, proof_parent=proof_parent)
        self.counts[f"candidate:{action.move.value}"] += 1
        return result

    def verify_completed(self, game, candidate, raw, **arguments):
        if not self.counts["verify_completed"]:
            tx = Transaction.parse(raw)
            changed = replace(tx, outputs=(replace(tx.outputs[0], value=tx.outputs[0].value - 1), *tx.outputs[1:]))
            self.reject(self.api.Rejection.CANDIDATE_MISMATCH, "verify_completed", game, candidate,
                        changed.serialize(), **arguments)
            self.reject(self.api.Rejection.SCRIPT_REJECTED, "verify_completed", game, candidate,
                        tx.with_script(1, b"").serialize(), **arguments)
        result = self.check("verify_completed", game, candidate, raw, **arguments)
        assert result.script_receipt["status"] == "accepted"
        return result


def play_seat(legacy_package, arguments):
    sys.path.insert(0, str(PEER))
    import player
    import poker_v1 as api

    tested = []

    class ComparedContract(player.PokerContractV1):
        def __init__(self, package, seats, *, manifest_sha256=None):
            assert manifest_sha256, "strict flag did not supply the package manifest digest"
            super().__init__(package, seats, manifest_sha256=manifest_sha256)
            self.legacy_package = legacy_package
            self.legacy_seats = seats
            self.initializations = 0

        def initial_state(self, hand_id):
            state = super().initial_state(hand_id)
            assert state == api.initial_state(self.legacy_package, self.legacy_seats, hand_id)
            self.initializations += 1
            return state

        def bind(self, table):
            paired = ComparedHost(api.PokerV1(self.legacy_package, table), super().bind(table), api)
            tested.append((self, paired))
            return paired

    player.PokerContractV1 = ComparedContract
    sys.argv = [str(PEER / "player.py"), *arguments]
    player.main()
    assert len(tested) == 1, "one strict contract should be bound for each hand"
    contract, host = tested[0]
    assert contract.initializations == 1, "strict contract did not initialize its opening snapshot"
    seat, directory = int(arguments[0]), Path(arguments[1])
    report = {"seat": seat, "initializations": contract.initializations, "comparisons": dict(host.counts),
              "matching_rejections": dict(host.rejections)}
    (directory / f"seat-{seat}" / "abi-equivalence.json").write_text(json.dumps(report, indent=2) + "\n")


def run_hand(directory, worker, package, legacy_package, seats, cli, *, paired_windows=False, all_in=False):
    directory.mkdir(mode=0o700, parents=True)
    (directory / "invitations").mkdir(mode=0o700)
    fingerprint = sha256((package / "manifest.json").read_bytes()).hexdigest()
    flags = ["--seats", str(seats), "--4thg", cli, "--poker-manifest-sha256", fingerprint]
    if paired_windows:
        flags.append("--paired-windows")
    if all_in:
        flags.append("--all-in")
    deadline = monotonic() + 300
    with ExitStack() as files:
        processes = []
        try:
            for seat in range(seats):
                output = files.enter_context((directory / f"seat-{seat}.jsonl").open("x"))
                errors = files.enter_context((directory / f"seat-{seat}.err").open("x"))
                command = [sys.executable, str(Path(__file__).resolve()), "--player", str(legacy_package), str(seat), str(directory),
                           str(worker), str(package), str(PEER / "fixtures/chain.json"), *flags]
                processes.append(subprocess.Popen(command, stdout=output, stderr=errors, start_new_session=True))
            while True:
                codes = [process.poll() for process in processes]
                if any(code not in (None, 0) for code in codes):
                    raise RuntimeError(f"players failed {codes}, see {directory}/seat-*.err")
                if all(code == 0 for code in codes):
                    break
                if monotonic() >= deadline:
                    raise TimeoutError(f"players did not finish, see {directory}/seat-*.err")
                sleep(0.05)
        finally:
            for process in processes:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
            for process in processes:
                process.wait(timeout=10)

    paths = [directory / f"seat-{seat}" for seat in range(seats)]
    results = [json.loads((path / "result.json").read_bytes()) for path in paths]
    assert all(result == results[0] for result in results)
    summary = {**results[0], "player_pids": [process.pid for process in processes], "players_agreed": seats}
    (directory / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    replay = subprocess.check_output([sys.executable, str(PEER / "verify_run.py"), str(directory)], text=True)
    verified = json.loads(replay)
    reports = [json.loads((path / "abi-equivalence.json").read_bytes()) for path in paths]
    required_moves = {"candidate:raise_to", "candidate:call", "candidate:reveal_board", "candidate:settle"}
    if not all_in:
        required_moves.add("candidate:check")
    for report in reports:
        counts = report["comparisons"]
        assert counts["verify_completed"] == verified["verified_spends"] - 2, "not every host spend was compared"
        assert counts["release_board"] == 5 * seats
        assert counts["prepare_proofs"] >= 3 and required_moves <= counts.keys()
        assert {"candidate_mismatch", "early_reveal", "illegal_action", "invalid_material", "script_rejected",
                "stale_outpoint"} <= report["matching_rejections"].keys()
    return {"manifest_sha256": fingerprint,
            "legacy_wasm_sha256": sha256((legacy_package / "contract.wasm").read_bytes()).hexdigest(),
            "seats": seats, "all_in": all_in, "paired_windows": paired_windows,
            "verification": verified, "comparisons_by_seat": reports}


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--player":
        play_seat(Path(sys.argv[2]), sys.argv[3:])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("worker", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("--legacy-package", type=Path, help="optionally replay with a separate frozen legacy WASM package")
    parser.add_argument("--4thg", default="4thg", dest="cli")
    parser.add_argument("--paired-windows", action="store_true")
    parser.add_argument("--all-in", action="store_true", help="also compare an all-in hand at both table sizes")
    args = parser.parse_args()
    root = args.workspace.resolve()
    root.mkdir(mode=0o700, parents=True)
    legacy_package = (args.legacy_package or args.package).resolve()
    for seats in (2, 6):
        for all_in in ((False, True) if args.all_in else (False,)):
            label = f"{seats}-{'all-in' if all_in else 'ordinary'}"
            report = run_hand(root / label, args.worker.resolve(), args.package.resolve(), legacy_package, seats, args.cli,
                              paired_windows=args.paired_windows, all_in=all_in)
            (root / f"{label}.json").write_text(json.dumps(report, indent=2) + "\n")
            verified = report["verification"]
            print(f"{label}: {verified['verified_spends']} spends replayed, all {seats} legacy/strict pairs agreed", flush=True)


if __name__ == "__main__":
    main()
