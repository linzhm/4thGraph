"""Run the funded check-through hand over a local six-process peer mesh."""

import argparse
from collections import Counter
from contextlib import ExitStack
import gzip
from hashlib import sha256
from itertools import combinations
import json
import os
from pathlib import Path
import platform
import selectors
import socket
from statistics import median
import subprocess
import sys
from time import perf_counter_ns

from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Input, Transaction

from check_board_release import (
    ARCHIVE, NO_OUTPOINT, PACKET_BYTES, SLOTS, STREETS, PreparedSeat, accepted_state, assemble, rebuild,
)
from check_dynamic_raise import compile_action_wasm
from check_funded_flop import FlopWasm, planner_request
from check_reveal_script import affine, witness
from check_signed_private_spends import BSV_CHRONICLE_FIXTURE_HEIGHT, SEATS, run_plan, test_key
from replay_e02_forth import PROJECT
from setup_race import check

BRANCH = "check-through"
CLOSES = {
    f"{BRANCH}/6-call": "flop",
    f"flop-betting/{BRANCH}/6-check": "turn",
    f"{BRANCH}/turn-check/6": "river",
}
BAD_CLOSE = "reject/closing-check-substituted-river-lock"
TIMEOUT = 90


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def receive(channel, length):
    data = bytearray()
    while len(data) < length:
        part = channel.recv(length - len(data))
        check(part, "peer disconnected")
        data.extend(part)
    return bytes(data)


def outpoint(txid):
    return Input(bytes.fromhex(txid)[::-1], 0).outpoint()


def ms(start, end):
    return round((end - start) / 1_000_000, 3)


class Player:
    def __init__(self, planner, workspace, seat, channels):
        self.seat = seat
        self.links = channels
        self.head = None
        self.accepted = {}
        self.used = set()
        self.pending = list(SLOTS)
        self.bundles = None
        self.receipts = {}
        start = perf_counter_ns()
        run = subprocess.run(
            [planner, "--board-mesh-seat", str(seat)], input=(workspace / "public-setup.json").read_bytes(),
            capture_output=True, timeout=TIMEOUT,
        )
        check(run.returncode == 0, run.stderr.decode())
        prepared = json.loads(run.stdout)
        shares = prepared["shares"]
        check(prepared["seat"] == seat and tuple(row["slot"] for row in shares) == SLOTS
              and all(row["sender"] == seat for row in shares), "planner returned another seat's data")
        self.hand = bytes.fromhex(prepared["hand_id"])
        self.deck = bytes.fromhex(prepared["deck"])
        self.ciphertexts = {row["slot"]: bytes.fromhex(row["ciphertext"]) for row in shares}
        self.table = {affine(bytes.fromhex(card)): number for number, card in enumerate(prepared["card_encodings"])}
        check(len(self.table) == 52, "non-distinct card table")
        self.gate = PreparedSeat((workspace / "release.wasm").read_bytes(), self.hand,
                                 self.deck, seat, b"".join(map(witness, shares)))
        self.builder = FlopWasm((workspace / "river.wasm").read_bytes())
        self.startup = {"seat": seat, "pid": os.getpid(), "peers": list(channels), "prepared_slots": list(SLOTS),
                        "hand": self.hand.hex(), "deck": self.deck.hex(),
                        "verify_deck_ms": round(prepared["verify_deck_ms"], 3),
                        "precompute_ms": round(prepared["precompute_ms"], 3),
                        "local_startup_ms": ms(start, perf_counter_ns())}

    def observation(self):
        if self.head is None:
            return None
        view = accepted_state(self.head, self.deck)
        check(view[2][:32] == self.hand, "accepted game output does not match verified hand")
        return view

    def probe(self, probes):
        # Fixed-size request frames carry a slot and a claimed outpoint. Each
        # receiver consults its own head and returns a length followed by any bytes.
        request = b"".join(bytes([slot]) + bytes.fromhex(point) for _, slot, point in probes)
        for channel in self.links.values():
            channel.sendall(request)
        view = self.observation()
        for channel in self.links.values():
            data = receive(channel, len(request))
            replies = bytearray()
            for at in range(0, len(data), 37):
                packet = self.gate.emit(data[at], data[at + 1:at + 37], view)
                check(not packet and self.gate.output_is_clear(), "peer request exposed cached share bytes")
                replies.extend(len(packet).to_bytes(2, "big") + packet)
            channel.sendall(replies)
        for channel in self.links.values():
            check(receive(channel, 2 * len(probes)) == bytes(2 * len(probes)), "premature peer response")
        return dict(Counter(reason for reason, _, _ in probes for _ in self.links))

    def verify(self, event, *, reveal=None):
        label, row = event["label"], event["row"]
        original = Transaction.parse(bytes.fromhex(event["spend"]))
        sources = {txid: Transaction.parse(bytes.fromhex(raw)) for txid, raw in event["sources"].items()}
        parents = {txid: self.accepted[txid] if txid in self.accepted else sources[txid]
                   for txid in row["parent_txids"]}
        used = {item.outpoint() for item in original.inputs}
        check(self.used.isdisjoint(used), (label, "already spent on the selected branch"))
        if label != "fund" and "/prepare-" not in label:
            check(self.head is not None and original.inputs[0].outpoint() == outpoint(self.head.txid()),
                  (label, "candidate does not consume the actual selected output"))
        spend = original
        if reveal:
            check(self.bundles is not None, "no P2P shares to build reveal")
            by_wire = {tx.txid_wire(): tx for tx in parents.values()}
            spend = rebuild(self.builder, reveal, original, self.head, by_wire, self.deck, self.bundles)
        result = validate_spend({
            "schema": REQUEST_SCHEMA, "transaction_hex": spend.serialize().hex(),
            "parents": [parent.serialize().hex() for parent in parents.values()],
            "utxo_heights": row["utxo_heights"], "spend_height": row["spend_height"],
            "activation_height": BSV_CHRONICLE_FIXTURE_HEIGHT,
        })
        if "utxo_heights" in result:
            result["utxo_heights"] = list(result["utxo_heights"])
        check(all(row.get(key) == value for key, value in result.items())
              and result["status"] == row["status"] and result["txid"] == row["txid"],
              (label, "chain-gang disagreed with the archive", result))
        self.receipts[label] = result
        if result["status"] == "accepted":
            self.accepted[result["txid"]] = spend
            self.used.update(used)
            if "/prepare-" not in label:
                self.head = spend
        if reveal:
            self.bundles = None
        return result["txid"]

    def open_street(self, street, close_start, close_verified):
        point, _, _ = view = self.observation()
        slots = STREETS[street]
        if street == "flop":
            # Preflop's state omits the deck field. Its authenticated game
            # locking program includes the deck literal for the Flop successor.
            check(push(self.deck) in script_operations(self.head.outputs[0].script),
                  "funded Flop lock does not commit to the verified deck")
        check(tuple(self.pending[:len(slots)]) == slots and self.bundles is None, "unexpected street")
        own = [self.gate.emit(slot, point, view) for slot in slots]
        check(all(len(packet) == PACKET_BYTES for packet in own), "locally verified close did not authorize release")
        for channel in self.links.values():
            channel.sendall(b"".join(own))
        sent = perf_counter_ns()
        packets = [[packet] for packet in own]
        for remote, channel in self.links.items():
            for slot, group in zip(slots, packets, strict=True):
                packet = receive(channel, PACKET_BYTES)
                check(packet[:38] == point + bytes([remote, slot]), "packet has wrong peer, slot or outpoint")
                group.append(packet)
        collected = perf_counter_ns()
        self.bundles = [assemble(group, point, slot, self.ciphertexts[slot], self.table)
                        for slot, group in zip(slots, packets, strict=True)]
        check(all(self.bundles), "P2P share set failed")
        opened = perf_counter_ns()
        del self.pending[:len(slots)]
        return {"point": f"{self.head.txid()}:0", "cards": [bundle[-1] for bundle in self.bundles],
                "peer_packets": len(slots) * len(self.links),
                "close_check_ms": ms(close_start, close_verified), "gate_and_send_ms": ms(close_verified, sent),
                "wait_for_all_shares_ms": ms(close_verified, collected), "close_to_cards_ms": ms(close_verified, opened),
                "observed_close_to_cards_ms": ms(close_start, opened), "opened_at_ns": opened}


def worker(args):
    seat, descriptors = args.worker
    links = {int(peer): socket.socket(fileno=fd)
             for peer, fd in json.loads(descriptors).items()}
    check(set(links) == set(range(SEATS)) - {int(seat)}, "missing peer channel")
    for channel in links.values():
        channel.settimeout(TIMEOUT)
    player = Player(args.planner, args.workspace, int(seat), links)
    print(json.dumps(player.startup), flush=True)
    for line in sys.stdin:
        command = json.loads(line)
        if "probe" in command:
            answer = player.probe(command["probe"])
        elif "showdown" in command:
            from check_river_showdown import RiverShowdown

            check(not player.pending and player.bundles is None, "cannot show before validating River")
            answer = RiverShowdown(player, args.planner, args.workspace, command["showdown"], receive).run()
        elif command.get("finish"):
            check(not player.pending and player.bundles is None, "hand did not reach River")
            print(json.dumps(player.receipts), flush=True)
            return
        else:
            event = json.loads((args.workspace / command["event"]).read_bytes())
            start = perf_counter_ns()
            txid = player.verify(event, reveal=command.get("reveal"))
            verified = perf_counter_ns()
            answer = {"txid": txid, "check_ms": ms(start, verified), "verified_at_ns": verified}
            if "close" in command:
                answer.update(player.open_street(command["close"], start, verified))
        print(json.dumps(answer), flush=True)
    raise ValueError("replay feed ended before River")


def workers(planner, workspace, children):
    with ExitStack() as stack:
        listener = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(TIMEOUT)
        descriptors = [{} for _ in range(SEATS)]
        for left, right in combinations(range(SEATS), 2):
            a = stack.enter_context(socket.create_connection(listener.getsockname(), timeout=TIMEOUT))
            b, address = listener.accept()
            stack.enter_context(b)
            check(address == a.getsockname(), "unexpected connection to local replay transport")
            for channel in (a, b):
                channel.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            descriptors[left][right] = a.fileno()
            descriptors[right][left] = b.fileno()
        for seat, fds in enumerate(descriptors):
            with (workspace / f"seat-{seat}.stderr").open("wb") as errors:
                children.append(subprocess.Popen(
                    [sys.executable, __file__, str(planner), str(workspace), "--worker", str(seat), json.dumps(fds)],
                    pass_fds=tuple(fds.values()), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                    text=True, bufsize=1,
                ))


def replies(children):
    result = []
    for seat, child in enumerate(children):
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            check(selector.select(TIMEOUT), (seat, "player reply timed out"))
        line = child.stdout.readline()
        check(line, (seat, "player stopped; inspect its stderr"))
        result.append(json.loads(line))
    return result


def exchange(children, message):
    for child in children:
        child.stdin.write(json.dumps(message) + "\n")
        child.stdin.flush()
    return replies(children)


def run_hand(planner, workspace, rows, raw, showdown_cli=None):
    children = []
    workers_started_at = perf_counter_ns()
    try:
        workers(planner, workspace, children)
        starts = replies(children)
        startup_ms = ms(workers_started_at, perf_counter_ns())
        check(len({start["pid"] for start in starts}) == SEATS, "workers are not separate processes")
        check(len({(start["hand"], start["deck"]) for start in starts}) == 1, "players verified different decks")
        return replay_hand(workspace, rows, raw, children, starts, startup_ms, showdown_cli)
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait()
            child.stdin.close()
            child.stdout.close()


def replay_hand(workspace, rows, raw, children, starts, startup_ms, showdown_cli):
    head = None
    pending = list(SLOTS)
    negatives = Counter()
    probes_by_head = {}
    streets = {}
    labels = [label for label, row in rows.items() if row["status"] == "accepted" and
              (label in ("fund", "activate") or label.startswith((f"{BRANCH}/", f"flop-betting/{BRANCH}/")))]
    game_txids = {rows[label]["txid"] for label in labels}
    check(CLOSES.keys() <= set(labels), "missing archived betting closes")

    def verify(label, **command):
        row = rows[label]
        name = "event-" + label.replace("/", "-") + ".json"
        # Accepted game and proof-funding parents come from each player's local
        # transaction history. The feed supplies independent fixture UTXOs.
        sources = {txid: raw[txid] for txid in row["parent_txids"] if txid not in game_txids}
        write_json(workspace / name, {"label": label, "row": row, "spend": raw[row["txid"]], "sources": sources})
        responses = exchange(children, {"event": name, **command})
        check(all(response["txid"] == row["txid"] for response in responses), "peers accepted different spends")
        return responses

    def probe(label, requests):
        answers = exchange(children, {"probe": [(reason, slot, point.hex()) for reason, slot, point in requests]})
        total = Counter()
        for answer in answers:
            total.update(answer)
        expected = Counter(reason for reason, _, _ in requests)
        check(total == {reason: count * SEATS * (SEATS - 1) for reason, count in expected.items()},
              (label, "incomplete peer denial coverage"))
        probes_by_head[label] = dict(total)
        negatives.update(total)

    probe("before-funding", [("no_observation", slot, NO_OUTPOINT) for slot in pending])
    for label in labels:
        street = label.rsplit("/", 1)[-1]
        if street in STREETS:
            accepted = verify(label, reveal=street)
            opened = streets[street]
            for times, result in zip(opened["per_seat"], accepted, strict=True):
                times["reveal_rebuild_and_check_ms"] = result["check_ms"]
                times["cards_to_reveal_accepted_ms"] = ms(times.pop("opened_at_ns"), result["verified_at_ns"])
            opened["reveal_txid"] = rows[label]["txid"]
        elif label in ("fund", "activate") or "/prepare-" in label:
            verify(label)
        else:
            close = CLOSES.get(label)
            requests = [("betting", slot, outpoint(head)) for slot in pending]
            if close:
                wanted = outpoint(rows[label]["txid"])
                requests.extend(("unverified_close", slot, wanted) for slot in STREETS[close])
                if close == "river":
                    verify(BAD_CLOSE)
                    requests.append(("invalid_close", STREETS[close][0], outpoint(rows[BAD_CLOSE]["txid"])))
            probe(label, requests)
            if close is None:
                verify(label)
            else:
                results = verify(label, close=close)
                wanted = outpoint(rows[label]["txid"])
                point = f"{rows[label]['txid']}:0"
                check(all(result["point"] == point and result["cards"] == results[0]["cards"] for result in results),
                      "players opened different cards or spent a different outpoint")
                slots = STREETS[close]
                del pending[:len(slots)]
                probe("authorized-" + close, [
                    ("stale_outpoint", slots[0], outpoint(head)),
                    ("wrong_txid", slots[0], bytes([wanted[0] ^ 1]) + wanted[1:]),
                    ("wrong_vout", slots[0], wanted[:32] + b"\x01\0\0\0"),
                    *(("future_slot", slot, wanted) for slot in pending),
                ])
                streets[close] = {"close_outpoint": point, "cards": results[0]["cards"],
                                  "per_seat": [{"seat": seat, **{
                                      key: value for key, value in result.items()
                                      if key not in ("point", "cards", "txid", "verified_at_ns", "check_ms")
                                  }} for seat, result in enumerate(results)]}
        if "/prepare-" not in label:
            head = rows[label]["txid"]
    continuation = {}
    if showdown_cli:
        from check_river_showdown import result_hash

        river = rows[f"{BRANCH}/river"]
        seats = exchange(children, {"showdown": {"cli": showdown_cli, "txid": river["txid"],
                                                 "height": river["spend_height"]}})
        evidence = json.loads((workspace / "showdown-evidence.json").read_bytes())
        check(all(seat["digest"] == result_hash(evidence) and seat["seat"] == i for i, seat in enumerate(seats)),
              "six showdown results differ")
        continuation = {"showdown": {"digest": seats[0]["digest"], "per_seat": seats,
                                     "actual": evidence["actual"], "fixture": evidence["unequal_all_in_fixture"]}}
    receipts = exchange(children, {"finish": True})
    check(all(seat == receipts[0] for seat in receipts), "chain-gang receipts differ between players")
    check(not pending and tuple(streets) == tuple(STREETS) and set(receipts[0]) == {*labels, BAD_CLOSE},
          "incomplete River replay")
    for child in children:
        check(child.wait(timeout=TIMEOUT) == 0, "player stopped with an error")
    return {"startup_ready_ms": startup_ms, "players": starts, "streets": streets, "rejections": dict(negatives),
            "probes": probes_by_head, "validated_spends_per_seat": len(labels), "chain_gang": receipts[0], **continuation}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    parser.add_argument("--runs", default=1, type=int)
    parser.add_argument("--showdown", action="store_true", help="continue the funded River through final payout")
    parser.add_argument("--worker", nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        return worker(args)
    check(args.runs > 0, "request at least one run")
    workspace, planner = args.workspace.resolve(), args.planner.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    index = json.loads((ARCHIVE / "river.json").read_bytes())
    archive = (ARCHIVE / "river.raw.json.gz").read_bytes()
    check(sha256(archive).hexdigest() == index["raw_sha256"], "funded archive changed")
    raw, rows = json.loads(gzip.decompress(archive)), index["cases"]
    fund = Transaction.parse(bytes.fromhex(raw[rows["fund"]["txid"]]))
    request = planner_request(fund, tuple(test_key(seat + 10) for seat in range(SEATS)), 5873)
    gate = compile_action_wasm(args.cli, PROJECT / "forth" / "board-release-exp.fth", workspace)
    builder = compile_action_wasm(args.cli, PROJECT / "forth" / "river-action.fth", workspace)
    start = perf_counter_ns()
    public = run_plan(planner, dict(request, board_mesh_setup=True))
    public_ms = ms(start, perf_counter_ns())
    check(set(public) == {"hand_id", "rules", "roster", "registrations", "shuffles"}, "setup is not public only")
    extra = {}
    if args.showdown:
        from check_river_showdown import build_artifacts

        extra = build_artifacts(args.cli, workspace)
    runs = []
    for ordinal in range(args.runs):
        # A fresh directory keeps old replay events invisible until this run
        # publishes them. Player stdout contains only cards after P2P collection.
        directory = workspace / f"run-{ordinal + 1}"
        directory.mkdir()
        write_json(directory / "public-setup.json", public)
        (directory / "release.wasm").write_bytes(gate)
        (directory / "river.wasm").write_bytes(builder)
        for name, artifact in extra.items():
            (directory / name).write_bytes(artifact)
        runs.append(run_hand(planner, directory, rows, raw, args.cli if args.showdown else None))
        write_json(directory / "receipt.json", runs[-1])
    receipt = runs[0]["chain_gang"]
    check(all(run.pop("chain_gang") == receipt for run in runs), "repeat runs produced different receipts")
    if args.showdown:
        check(len({run["showdown"]["digest"] for run in runs}) == 1, "showdown replay evidence differs across runs")
    summary = {}
    for street in STREETS:
        summary[street] = {}
        for field in ("close_check_ms", "gate_and_send_ms", "wait_for_all_shares_ms", "close_to_cards_ms",
                      "observed_close_to_cards_ms", "reveal_rebuild_and_check_ms", "cards_to_reveal_accepted_ms"):
            samples = [seat[field] for run in runs for seat in run["streets"][street]["per_seat"]]
            summary[street][field] = {"min": min(samples), "median": round(median(samples), 3), "max": max(samples)}
    report = {"issue": 405, "branch": BRANCH, "fund": f"{fund.txid()}:0",
              "host": {"platform": platform.platform(), "python": platform.python_version()},
              "transport": "15 full-duplex TCP loopback connections (TCP_NODELAY), direct peer packets",
              "archive_sha256": index["raw_sha256"], "gate_sha256": sha256(gate).hexdigest(),
              "builder_sha256": sha256(builder).hexdigest(), "public_setup_ms": public_ms,
              "chain_gang": receipt, "summary_ms": summary, "runs": runs}
    write_json(workspace / "board-mesh.json", report)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
