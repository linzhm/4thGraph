#!/usr/bin/env python3
"""Drive an isolated JSON holder transition through actual BSV regtest."""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import subprocess
import sys
from tempfile import TemporaryFile
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "fourthgraph/namespace/holder_transfer_regtest.py"


class Session:
    def __init__(self, process):
        self.process = process
        self.buffer = b""

    def send(self, value):
        self.process.stdin.write(json.dumps(value, separators=(",", ":")).encode() + b"\n")
        self.process.stdin.flush()

    def receive(self, *, timeout=180):
        deadline = monotonic() + timeout
        while b"\n" not in self.buffer:
            remaining = deadline - monotonic()
            if remaining <= 0 or not select.select([self.process.stdout], [], [], remaining)[0]:
                raise TimeoutError("holder fixture did not produce the expected event")
            raw = os.read(self.process.stdout.fileno(), 65536)
            if not raw:
                raise RuntimeError(f"holder fixture exited with {self.process.poll()}")
            self.buffer += raw
            if len(self.buffer) > 8 * 1024 * 1024:
                raise ValueError("holder fixture event exceeds its smoke limit")
        line, self.buffer = self.buffer.split(b"\n", 1)
        event = json.loads(line)
        print(json.dumps(event, separators=(",", ":")), flush=True)
        return event

    def expect(self, kind):
        event = self.receive()
        if event.get("event") != kind:
            raise AssertionError(f"expected {kind}: {event}")
        return event

    def act(self, value):
        self.send(value)
        return self.expect("result")["result"]


def verify_transfer(session, holder, pids):
    session.send({"role": "holder", "action": "transfer"})
    session.expect("requested")
    candidate = session.expect("candidate")["candidate"]
    assert candidate["operation"] == "transfer"
    assert candidate["candidate_id"] == sha256(bytes.fromhex(candidate["unsigned_tx"])).hexdigest()
    assert f'{candidate["lease_input"]["txid"]}:{candidate["lease_input"]["vout"]}' == holder["control_outpoint"]
    assert candidate["old_owner"] == holder["owner_hash160"] != candidate["new_owner"]
    assert candidate["zone_root"] == holder["zone_root"]
    assert candidate["expiry_height"] == holder["effective_expiry_height"] and candidate["fee_sats"] > 0
    session.send({"role": "holder", "action": "approve", "candidate_id": "00" * 32})
    session.expect("rejected")
    session.send({"role": "holder", "action": "approve", "candidate_id": candidate["candidate_id"]})
    session.expect("approved")
    boundary = session.expect("boundary")
    assert boundary["old_authorization"] == "rejected"
    transferred = session.expect("view")
    assert transferred["phase"] == "after_child_transfer"
    pids.extend(transferred["provider_pids"].values())
    assert len(set(pids)) == 6
    assert transferred["control_outpoint"] != holder["control_outpoint"]
    assert transferred["owner_hash160"] == candidate["new_owner"]
    assert transferred["zone_root"] == candidate["zone_root"]
    assert transferred["effective_expiry_height"] == candidate["expiry_height"]
    assert session.act({"role": "visitor", "action": "resolve"})["status"] == "evidence_unavailable"
    session.send({"role": "holder", "action": "update_policy"})
    session.expect("requested")
    update = session.expect("candidate")["candidate"]
    assert update["operation"] == "update"
    assert update["candidate_id"] == sha256(bytes.fromhex(update["unsigned_tx"])).hexdigest()
    assert f'{update["lease_input"]["txid"]}:{update["lease_input"]["vout"]}' == transferred["control_outpoint"]
    assert update["new_owner"] == update["old_owner"] == candidate["new_owner"]
    assert update["round_id"] == candidate["round_id"] and update["zone_root"] != candidate["zone_root"]
    session.send({"role": "holder", "action": "approve", "candidate_id": update["candidate_id"]})
    session.expect("approved")
    final = session.expect("view")
    assert final["phase"] == "after_child_policy_update"
    pids.extend(final["provider_pids"].values())
    assert len(set(pids)) == 9
    assert final["owner_hash160"] == candidate["new_owner"] and final["zone_root"] == update["zone_root"]
    assert session.act({"role": "visitor", "action": "resolve"})["status"] == "record"
    session.send({"role": "visitor", "action": "resolve"})
    cached = session.expect("result")
    assert cached["result"]["ns_source"] == "cache" and cached["traffic"] == []


def verify_renewal(session, holder, initial, pids):
    session.send({"role": "holder", "action": "renew"})
    session.expect("requested")
    candidate = session.expect("candidate")["candidate"]
    assert candidate["operation"] == "renew"
    assert candidate["candidate_id"] == sha256(bytes.fromhex(candidate["unsigned_tx"])).hexdigest()
    assert f'{candidate["lease_input"]["txid"]}:{candidate["lease_input"]["vout"]}' == holder["control_outpoint"]
    assert candidate["owner_hash160"] == holder["owner_hash160"]
    assert candidate["zone_root"] == holder["zone_root"]
    assert candidate["expiry_height"] - candidate["old_expiry_height"] == 20
    assert candidate["effective_expiry_height"] == holder["effective_expiry_height"] < candidate["expiry_height"]
    assert candidate["payment"]["vout"] == 1 and candidate["payment"]["sats"] == 5000
    assert candidate["payment"]["script_pubkey"].startswith("76a914") and candidate["fee_sats"] > 0
    session.send({"role": "holder", "action": "approve", "candidate_id": "00" * 32})
    session.expect("rejected")
    session.send({"role": "holder", "action": "approve", "candidate_id": candidate["candidate_id"]})
    session.expect("approved")
    boundary = session.expect("boundary")
    assert boundary["old_authorization"] == "rejected"
    assert boundary["verified_at_previous_target"] == initial["state"]["view"]["target"]
    renewed = session.expect("view")
    assert renewed["phase"] == "after_child_renewal" and renewed["next_holder_action"] == "republish"
    pids.extend(renewed["provider_pids"].values())
    assert len(set(pids)) == 6
    view = renewed["state"]["view"]
    assert view["target"] != holder["target"] and view["height"] == holder["height"] + 1
    assert renewed["control_outpoint"] != holder["control_outpoint"]
    assert renewed["owner_hash160"] == holder["owner_hash160"] and renewed["zone_root"] == holder["zone_root"]
    assert renewed["lease_expiry_height"] == candidate["expiry_height"]
    assert renewed["effective_expiry_height"] == candidate["effective_expiry_height"]
    unavailable = session.act({"role": "visitor", "action": "resolve"})
    assert unavailable["status"] == "evidence_unavailable" and unavailable["target"] == view["target"]
    session.send({"role": "holder", "action": "republish"})
    published = session.expect("published")
    assert published["target"] == view["target"] and published["control_outpoint"] == renewed["control_outpoint"]
    answer = session.act({"role": "visitor", "action": "resolve", "compare_sources": True})
    assert answer["status"] == "record" and answer["value"] == "192.0.2.57"
    assert answer["target"] == view["target"] and answer["control_outpoint"] == renewed["control_outpoint"]
    assert {item["origin"] for item in answer["sources"]} == set(renewed["provider_pids"])
    assert all(item["status"] == "verified" for item in answer["sources"])
    session.send({"role": "visitor", "action": "resolve"})
    cached = session.expect("result")
    assert cached["result"]["ns_source"] == "cache" and cached["traffic"] == []


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", required=True)
    parser.add_argument("--native", required=True)
    parser.add_argument("--zone-manifest", required=True)
    parser.add_argument("--zone-manifest-sha256", required=True)
    parser.add_argument("--flow", choices=("transfer", "renew"), default="transfer")
    args = parser.parse_args()
    command = [sys.executable, str(DRIVER), "--fourthgraph", args.fourthgraph, "--native", args.native,
               "--zone-manifest", args.zone_manifest, "--zone-manifest-sha256", args.zone_manifest_sha256,
               "--flow", args.flow]
    with TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors)
        try:
            session = Session(process)
            session.expect("started")
            fixture = Path(session.expect("fixture")["directory"])
            node = session.expect("node")["name"]
            initial = session.expect("view")
            phase = "before_child_renewal" if args.flow == "renew" else "before_child_transfer"
            assert initial["phase"] == phase
            pids = list(initial["provider_pids"].values())
            assert len(pids) == len(set(pids)) == 3
            assert session.act({"role": "root", "action": "verify"})["status"] == "verified"
            holder = session.act({"role": "holder", "action": "inspect"})
            assert holder["status"] == "verified"
            assert session.act({"role": "visitor", "action": "resolve"})["status"] == "record"
            session.send({"role": "visitor", "action": "resolve"})
            cached = session.expect("result")
            assert cached["result"]["ns_source"] == "cache" and cached["traffic"] == []
            assert session.act({"role": "server", "action": "inspect"})["status"] == "verified"
            if args.flow == "renew":
                verify_renewal(session, holder, initial, pids)
            else:
                verify_transfer(session, holder, pids)
            session.send({"action": "stop"})
            session.expect("stopped")
            if process.wait(timeout=30) != 0:
                raise RuntimeError("holder fixture exited unsuccessfully")
            listing = subprocess.run(["container", "list", "--all", "--format", "json"],
                                     capture_output=True, check=True, timeout=30)
            if any(item.get("id") == node for item in json.loads(listing.stdout)):
                raise RuntimeError(f"isolated node still exists: {node}")
            if fixture.exists():
                raise RuntimeError(f"isolated fixture directory still exists: {fixture}")
            for pid in pids:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    continue
                raise RuntimeError(f"isolated Overlay process still exists: {pid}")
            print(f"PASS: four roles, approved {args.flow} and verified successor publication", flush=True)
        except BaseException:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            errors.seek(0)
            sys.stderr.buffer.write(errors.read())
            raise


if __name__ == "__main__":
    main()
