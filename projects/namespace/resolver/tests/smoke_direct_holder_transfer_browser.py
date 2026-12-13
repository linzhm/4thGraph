#!/usr/bin/env python3
"""Run the live browser HTTP workflow on an isolated BSV v1.2.3 node."""

import argparse
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shlex
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from smoke_direct_holder_transfer_cli import (
    MIRROR, ROOT, SOURCES, add_auction_arguments, auction_arguments, check_auction_receipt, fixture_wallet,
)


WAIT = 240
SIGNER_WAIT = 20
VISITOR = {"role": "visitor", "action": "resolve", "compare_sources": True}


def eventually(read, expect, *, timeout=WAIT):
    deadline = monotonic() + timeout
    while True:
        result = read()
        if expect(result):
            return result
        if monotonic() >= deadline:
            raise AssertionError(f"timed out waiting for expected result: {result!r}")
        sleep(0.1)


def gated_wallet(checkout, directory, wrong_owner):
    with (directory / "wallet-entered").open("ab") as calls:
        calls.write(b"x")
    eventually((directory / "release-wallet").exists, bool, timeout=SIGNER_WAIT)
    fixture_wallet(checkout, directory / "approval.json", wrong_owner)


def request(url, endpoint, body=None, *, origin=None):
    headers, raw = {}, None
    if body is not None:
        headers = {"Content-Type": "application/json", "Origin": url if origin is None else origin}
        raw = json.dumps(body).encode()
    try:
        with urlopen(Request(url + endpoint, data=raw, headers=headers), timeout=10) as response:
            content = json.load(response) if endpoint.startswith("/api/") else response.read()
            return response.status, content
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


def stop_owned_overlay(runner, endpoint):
    address = urlsplit(endpoint)
    if address.scheme != "http" or address.hostname != "127.0.0.1" or not address.port:
        raise ValueError("expected a loopback Overlay endpoint")
    entry = ROOT / "fourthgraph/namespace/overlay/host.mjs"

    def owns_endpoint(pid):
        result = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "ppid=", "-o", "command="],
                                check=False, capture_output=True, text=True, timeout=3)
        fields = result.stdout.split(None, 1)
        if result.returncode or len(fields) != 2 or fields[0] != str(runner.pid):
            return False
        executable, _, command = fields[1].partition(" ")
        return (Path(executable).name == "node" and command.startswith(f"{entry} ")
                and command.split()[-1] == str(address.port))

    children = subprocess.run(["pgrep", "-P", str(runner.pid)], check=True,
                              capture_output=True, text=True, timeout=3)
    targets = [int(pid) for pid in children.stdout.split() if owns_endpoint(pid)]
    if len(targets) != 1 or runner.poll() is not None:
        raise RuntimeError("expected one Overlay child of this test runner")
    pid = targets[0]
    if not owns_endpoint(pid):
        raise RuntimeError("Overlay ownership changed before signal")
    os.kill(pid, signal.SIGTERM)
    eventually(lambda: not owns_endpoint(pid), bool, timeout=5)


def exercise(url, directory, runner, *, wrong_owner, handoff_failure, auction_expected):
    def state():
        code, response = request(url, "/api/state")
        assert code == 200, response
        assert response["mode"] == "local_direct_live_regtest"
        return response

    def act(body, **headers):
        return request(url, "/api/action", body, **headers)

    def check(body):
        code, response = act(body)
        assert code == 200, response
        return response

    def update(phase, action):
        return {"role": "holder", "action": action, "target": phase["view"]["target"],
                "control_outpoint": phase["live"]["control_outpoint"]}

    def pending(body):
        code, response = act(body)
        assert code in (200, 202) and response["status"] == "pending", (code, response)

    code, page = request(url, "/")
    assert code == 200 and b'id="action-form"' in page
    current = eventually(state, lambda value: value["live"]["status"] in ("ready", "failed"))
    assert current["live"]["status"] == "ready", current
    assert current["live"]["phase"] == "current" and current["view"]["height"] == 125
    receipt = check_auction_receipt(current, auction_expected)
    providers = current["provider_endpoints"]
    assert sorted(providers) == SOURCES and len(set(providers.values())) == 3
    initial = check(VISITOR)
    assert initial["status"] == "record" and initial["value"] == "192.0.2.48"
    holder = check({"role": "holder", "action": "inspect", "provider": MIRROR})
    assert holder["status"] == "verified" and holder["control_outpoint"] == current["live"]["control_outpoint"]
    approval = {**current["view"], "control_outpoint": holder["control_outpoint"],
                "owner_hash160": holder["owner_hash160"]}
    (directory / "approval.json").write_text(json.dumps(approval), encoding="utf-8")

    transfer = update(current, "transfer")
    assert act(transfer, origin="https://other.invalid")[0] == 403
    assert act(transfer | {"role": "visitor"})[0] == 400
    assert act(transfer | {"target": "00" * 32})[0] == 409
    assert act(transfer | {"control_outpoint": "00" * 32 + ":0"})[0] == 409
    assert act(update(current, "republish"))[0] == 409
    assert not (directory / "wallet-entered").exists()

    pending(transfer)
    eventually((directory / "wallet-entered").exists, bool, timeout=30)
    in_flight = state()
    assert in_flight["live"]["status"] == "transferring"
    assert in_flight["view"] is None and in_flight["live"]["control_outpoint"] is None
    assert "wasm_auction" not in in_flight
    code, duplicate = act(transfer)
    assert code == 409 or (code in (200, 202) and duplicate["status"] == "pending")
    blocked = check(VISITOR)
    assert blocked["status"] == "evidence_unavailable" and "value" not in blocked
    assert not (directory / "wallet-receipt.json").exists()
    if handoff_failure:
        stop_owned_overlay(runner, providers[MIRROR])
    (directory / "release-wallet").touch(exist_ok=False)

    after = eventually(state, lambda value: value["live"]["status"] in ("ready", "failed"))
    assert (directory / "wallet-receipt.json").is_file()
    if wrong_owner or handoff_failure:
        assert after["live"]["status"] == "failed", after
        assert after["live"]["phase"] != "child_transfer"
        assert after["live"]["transfer_confirmed"] is handoff_failure
        assert after["view"] is None and after["live"]["control_outpoint"] is None
        assert (after.get("view") or {}).get("height") in (None, 125)
        unavailable = check(VISITOR)
        assert unavailable["status"] == "evidence_unavailable" and "value" not in unavailable
        assert act(transfer)[0] == 409
        assert (directory / "wallet-entered").read_bytes() == b"x"
        if handoff_failure:
            assert "Overlay did not activate the selected view" in after["live"]["error"]
            return {"status": "handoff_failed", "node_transfer_confirmed": True,
                    "child_transfer_view_published": False, "wallet_invocations": 1}
        return {"status": "rejected", "last_height": 125, "child_transfer_view_published": False}

    assert after["live"]["status"] == "ready" and after["live"]["phase"] == "child_transfer", after
    assert after["live"]["transfer_confirmed"]
    assert after["view"]["height"] == 126 and after["view"]["target"] != current["view"]["target"]
    assert check_auction_receipt(after, auction_expected) == receipt
    assert after["live"]["control_outpoint"] != approval["control_outpoint"]
    assert after["provider_endpoints"] == providers
    denied = check(VISITOR)
    assert denied["status"] == "evidence_unavailable" and "value" not in denied
    assert act(transfer)[0] == 409
    assert act(update(current, "republish"))[0] == 409

    pending(update(after, "republish"))
    published = eventually(state, lambda value: value["live"]["phase"] == "published")
    assert published["view"] == after["view"] and published["provider_endpoints"] == providers
    assert check_auction_receipt(published, auction_expected) == receipt
    target = after["view"]["target"]
    visitor = check(VISITOR | {"refresh": True})
    assert (visitor["status"], visitor["value"], visitor["target"]) == ("record", "192.0.2.50", target)
    assert sorted(row["origin"] for row in visitor["sources"] if row["status"] == "verified") == SOURCES
    inspected = check({"role": "holder", "action": "inspect", "provider": MIRROR})
    assert (inspected["status"], inspected["control_outpoint"], inspected["target"]) == (
        "verified", after["live"]["control_outpoint"], target)
    root = check({"role": "root", "action": "verify", "provider": MIRROR})
    assert (root["status"], root["root_outpoint"], root["target"]) == (
        "verified", approval["root_outpoint"], target)
    server = check({"role": "server", "action": "inspect", "provider": MIRROR})
    assert (server["status"], server["answer"]["value"], server["answer"]["target"]) == (
        "verified", "192.0.2.50", target)
    assert (directory / "wallet-entered").read_bytes() == b"x"
    result = {"status": "passed", "heights": [125, 126], "old_authorization": denied["status"],
              "new_value": visitor["value"], "providers": len(providers)}
    if receipt is not None:
        result["wasm_auction"] = receipt
    return result


def smoke(checkout, *, wrong_owner, handoff_failure, auction_args, auction_expected):
    with TemporaryDirectory(prefix="yns-direct-browser-smoke-") as temporary, TemporaryFile() as errors:
        directory = Path(temporary)
        wallet = [sys.executable, str(Path(__file__).resolve()), "--node-fourthgraph", str(checkout),
                  "--gated-wallet", str(directory)]
        if wrong_owner:
            wallet.append("--wrong-owner")
        command = [sys.executable, str(ROOT / "fourthgraph/namespace/role_demo_direct_live.py"),
                   "--node-fourthgraph", str(checkout), "--wallet-command", shlex.join(wallet),
                   "--browser-port", "0", *auction_args]
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, text=True, encoding="utf-8") as process:
            addresses = Queue()

            def watch():
                for line in process.stdout:
                    if re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", line.strip()):
                        addresses.put(line.strip())
                addresses.put(None)

            reader = Thread(target=watch, daemon=True)
            reader.start()
            try:
                try:
                    url = addresses.get(timeout=30)
                except Empty as error:
                    raise AssertionError("browser address was not announced") from error
                assert url is not None, "browser service stopped before announcing its address"
                result = exercise(url, directory, process, wrong_owner=wrong_owner, handoff_failure=handoff_failure,
                                  auction_expected=auction_expected)
                process.terminate()
                assert process.wait(timeout=20) == 0, "browser service did not shut down cleanly"
                return result
            except (AssertionError, KeyError, OSError, ValueError, subprocess.TimeoutExpired):
                errors.seek(0)
                print(errors.read().decode("utf-8", errors="replace"), file=sys.stderr, end="")
                raise
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                reader.join(timeout=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node-fourthgraph", required=True, type=Path)
    parser.add_argument("--gated-wallet", type=Path, help=argparse.SUPPRESS)
    add_auction_arguments(parser)
    failures = parser.add_mutually_exclusive_group()
    failures.add_argument("--wrong-owner", action="store_true", help="return a signature from the wrong holder")
    failures.add_argument("--handoff-failure", action="store_true",
                          help="stop one owned Overlay before its handoff to the confirmed successor")
    args = parser.parse_args()
    checkout = args.node_fourthgraph.resolve(strict=True)
    if args.gated_wallet is None:
        auction_args, auction_expected = auction_arguments(parser, args)
        result = smoke(checkout, wrong_owner=args.wrong_owner, handoff_failure=args.handoff_failure,
                       auction_args=auction_args, auction_expected=auction_expected)
        print(json.dumps(result, sort_keys=True))
    else:
        gated_wallet(checkout, args.gated_wallet, args.wrong_owner)


if __name__ == "__main__":
    main()
