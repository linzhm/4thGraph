#!/usr/bin/env python3
"""Run a live four-role transfer or renewal on an isolated BSV v1.2.3 node."""

import argparse
from hashlib import new, sha256
import json
import os
from pathlib import Path
from queue import Empty, Queue
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Thread
from time import monotonic


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "yns.direct-regtest-transfer-signing/1"
RENEWAL_SCHEMA = "yns.direct-regtest-renewal-signing/1"
REGTEST = "0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206"
RULES = "ef02b6aa58007ae00240fdf8aa9b46a7dd31993ba06db4c0ce3ad5a42fe5fcf7"
MIRROR = "https://mirror.yns.test"
SOURCES = ["https://mirror.yns.test", "https://new.yns.test", "https://old.yns.test"]
WAIT_SECONDS = 300
SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def fixture_wallet(checkout, approval_path, wrong_owner):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils

    sys.path.insert(0, str(checkout / "src"))
    from fourthgraph.bsv import transaction as tx

    request = json.load(sys.stdin)
    renewing = request["schema"] == RENEWAL_SCHEMA
    assert request["schema"] in (SCHEMA, RENEWAL_SCHEMA) and request["rules"] == RULES and request["chain"] == REGTEST
    assert request["target"] == request["view"]["target"]
    assert request["height"] == request["view"]["height"] == 125
    header = bytes.fromhex(request["view"]["headers"][-1])
    assert len(header) == 80 and tx.hash256(header)[::-1].hex() == request["target"]

    candidate_raw = bytes.fromhex(request["unsigned_tx"])
    candidate_id = sha256(candidate_raw).hexdigest()
    assert candidate_id == request["candidate_id"]
    candidate = tx.Transaction.parse(candidate_raw)
    previous = tx.Transaction.parse(bytes.fromhex(request["previous_tx"]))
    funding = tx.Transaction.parse(bytes.fromhex(request["funding_tx"]))
    assert candidate.version == 2 and candidate.locktime == 0
    assert len(candidate.inputs) == 2 and len(candidate.outputs) == (2 if renewing else 1)
    assert request["lease_input"] == {"txid": previous.txid(), "vout": 0}
    assert request["funding_input"] == {"txid": funding.txid(), "vout": 11}
    assert candidate.inputs == (tx.Input(previous.txid_wire(), 0), tx.Input(funding.txid_wire(), 11))
    assert request["fee_sats"] == 25_000
    assert funding.outputs[11].value == request["fee_sats"] + (2_000 if renewing else 0)

    def controller(scalar):
        key = ec.derive_private_key(scalar, ec.SECP256K1())
        public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)
        return key, public, new("ripemd160", sha256(public).digest()).digest()

    owner, public, owner_hash = controller(12)
    buyer, _, buyer_hash = controller(13)
    assert public.hex() == request["owner_public_key"]
    old, proposed = previous.outputs[0], candidate.outputs[0]
    lock = old.script
    assert lock[:3] == b"\x4c\x81\x03" and lock[131] == 0xab and lock[35:55] == owner_hash
    assert old.value == proposed.value == 22_000
    if renewing:
        fixture = checkout / "projects/namespace/reference/fixtures/direct-fixed-experiment/public-profile.json"
        payee = bytes.fromhex(json.loads(fixture.read_bytes())["prefix_payees"][0])
        payment = tx.Output(2_000, b"\x76\xa9\x14" + payee + b"\x88\xac")
        current_credits = int.from_bytes(lock[87:91], "little")
        assert proposed.script == lock[:87] + (current_credits + 10).to_bytes(4, "little") + lock[91:]
        assert candidate.outputs[1] == payment
        assert request["renewal"] == {"old_credits": current_credits, "new_credits": current_credits + 10,
                                     "payment_sats": 2_000, "payment_script": payment.script.hex()}
    else:
        assert proposed.script == lock[:35] + buyer_hash + lock[55:]
    digest = tx.hash256(tx.preimage_forkid(candidate, 0, old.value, lock[132:], 0x41))
    assert digest.hex() == request["digest"]
    if approval_path is not None:
        approval = json.loads(approval_path.read_bytes())
        for field in ("target", "height", "root_outpoint"):
            assert request[field] == approval[field]
        assert f"{previous.txid()}:0" == approval["control_outpoint"]
        assert owner_hash.hex() == approval["owner_hash160"]

    key = buyer if wrong_owner else owner
    der = key.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
    r, s = utils.decode_dss_signature(der)
    signature = utils.encode_dss_signature(r, min(s, SECP256K1_ORDER - s)) + b"\x41"
    if approval_path is not None:
        with approval_path.with_name("wallet-receipt.json").open("x") as receipt:
            json.dump({"candidate_id": candidate_id, "fee_sats": request["fee_sats"],
                       "signed_digest": digest.hex()}, receipt)
    print(json.dumps({"candidate_id": candidate_id, "signature": signature.hex()}), flush=True)


def add_auction_arguments(parser):
    parser.add_argument("--auction-wasm-manifest", type=Path)
    parser.add_argument("--auction-wasm-sha256")


def auction_arguments(parser, args):
    if (args.auction_wasm_manifest is None) != (args.auction_wasm_sha256 is None):
        parser.error("--auction-wasm-manifest and --auction-wasm-sha256 must be supplied together")
    if args.auction_wasm_manifest is None:
        return [], None
    manifest = args.auction_wasm_manifest.resolve(strict=True)
    return ["--auction-wasm-manifest", str(manifest), "--auction-wasm-sha256", args.auction_wasm_sha256], {
        "manifest_sha256": args.auction_wasm_sha256, "module_sha256": json.loads(manifest.read_bytes())["module"]["sha256"],
    }


def check_auction_receipt(view, expected):
    receipt = view.get("wasm_auction")
    if expected is None:
        assert receipt is None, receipt
        return None
    assert isinstance(receipt, dict), receipt
    assert {key: receipt[key] for key in expected} == expected
    assert receipt["operations"] == ["open", "bid", "settle"]
    assert receipt["domains"] == ["mo", "pay.mo"]
    rows = receipt["confirmed"]
    assert [(row["operation"], row["height"]) for row in rows] == [
        ("open", 105), ("bid", 106), ("settle", 112),
        ("child_open", 118), ("child_bid", 119), ("child_settle", 122),
    ]
    assert len({row["txid"] for row in rows}) == 6
    assert all(row["transaction_bytes"] > sum(row["script_sig_bytes"]) > 0 for row in rows)
    return receipt


def exercise(process, approval_path, errors, wrong_owner, auction_expected, *, holder_flow="transfer", lease_expected=None):
    lines = Queue()

    def read_output():
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    reader = Thread(target=read_output, daemon=True)
    reader.start()
    deadline = monotonic() + WAIT_SECONDS

    def output(event):
        try:
            line = lines.get(timeout=max(0, deadline - monotonic()))
        except Empty as error:
            raise AssertionError(f"timed out waiting for {event}") from error
        if event is None:
            assert line is None, f"unexpected view or answer after rejected signature: {line!r}"
            return None
        assert line is not None, f"demo stopped while waiting for {event}"
        message = json.loads(line)
        assert message["event"] == event, message
        return message

    def send(**request):
        process.stdin.write(json.dumps(request) + "\n")
        process.stdin.flush()

    def action(role, operation, **fields):
        send(role=role, action=operation, **fields)
        return output("answer")["result"]

    renewing = holder_flow == "renew"
    phase = "child_live_renew" if renewing else "child_transfer"
    next_value = "192.0.2.48" if renewing else "192.0.2.50"
    try:
        current = output("view")
        assert current["phase"] == "current" and current["view"]["height"] == 125
        assert current["holder_action"] == holder_flow
        receipt = check_auction_receipt(current, auction_expected)
        initial = action("visitor", "resolve", compare_sources=True)
        assert (initial["status"], initial["value"], initial["target"], initial["control_outpoint"]) == (
            "record", "192.0.2.48", current["view"]["target"], current["control_outpoint"])
        approval = {**current["view"], "control_outpoint": current["control_outpoint"],
                    "owner_hash160": current["owner_hash160"]}
        approval_path.write_text(json.dumps(approval), encoding="utf-8")
        wallet_receipt = approval_path.with_name("wallet-receipt.json")
        request = {"role": "holder", "action": holder_flow}
        if renewing:
            request |= {"target": current["view"]["target"], "control_outpoint": current["control_outpoint"]}
            send(**(request | {"control_outpoint": "00" * 32 + ":0"}))
            assert output("action_rejected")["reason"] == "holder action differs from the approved view"
            assert not wallet_receipt.exists()
        send(**request)
        if wrong_owner:
            output(None)
            assert process.wait(timeout=10) != 0
            errors.seek(0)
            assert b"owner signature does not verify for the reviewed candidate" in errors.read()
            assert wallet_receipt.is_file()
            return {"status": "rejected", "last_height": 125, f"{phase}_view_published": False}

        moved = output("view")
        target, height = moved["view"]["target"], moved["view"]["height"]
        assert moved["phase"] == phase and height == 126
        assert moved["view_sha256"] != current["view_sha256"] and target != current["view"]["target"]
        assert moved["control_outpoint"] != current["control_outpoint"]
        assert (moved["owner_hash160"] == current["owner_hash160"]) is renewing
        if renewing:
            assert (current["expiry_height"], moved["expiry_height"]) == (152, 162)
            assert current["effective_expiry_height"] == moved["effective_expiry_height"] == 132
            wasm = moved["wasm_lease"]
            assert {field: wasm[field] for field in lease_expected} == lease_expected
            confirmed, = wasm["confirmed"]
            assert (confirmed["operation"], confirmed["txid"], confirmed["block"], confirmed["height"],
                    confirmed["inputs"][0], confirmed["renewal_payment_sats"], confirmed["lease_expiry_height"]) == (
                        phase, moved["control_outpoint"].split(":")[0], target, height,
                        current["control_outpoint"], 2_000, 162)
        assert check_auction_receipt(moved, auction_expected) == receipt
        assert wallet_receipt.is_file()
        denied = action("visitor", "resolve", compare_sources=True)
        assert (denied["status"], denied["target"]) == ("evidence_unavailable", target) and "value" not in denied

        send(role="holder", action="republish")
        published = output("published")
        assert (published["control_outpoint"], published["target"]) == (moved["control_outpoint"], target)
        accepted = action("visitor", "resolve", compare_sources=True, refresh=True)
        assert (accepted["status"], accepted["value"], accepted["control_outpoint"], accepted["target"]) == (
            "record", next_value, moved["control_outpoint"], target)
        sources = sorted(row["origin"] for row in accepted["sources"] if row["status"] == "verified")
        assert sources == SOURCES

        holder = action("holder", "inspect", provider=MIRROR)
        assert (holder["status"], holder["control_outpoint"], holder["owner_hash160"], holder["target"]) == (
            "verified", moved["control_outpoint"], moved["owner_hash160"], target)
        root = action("root", "verify", provider=MIRROR)
        assert (root["status"], root["root_outpoint"], root["target"]) == (
            "verified", current["view"]["root_outpoint"], target)
        server = action("server", "inspect", provider=MIRROR)
        assert (server["status"], server["answer"]["value"], server["answer"]["target"]) == (
            "verified", next_value, target)

        send(action="stop")
        output("stopped")
        assert process.wait(timeout=10) == 0
        result = {"status": "passed", "heights": [125, height], "first_value": initial["value"],
                  "old_authorization": denied["status"], "new_value": accepted["value"], "sources": sources,
                  "before": current["control_outpoint"], "after": moved["control_outpoint"]}
        if receipt is not None:
            result["wasm_auction"] = receipt
        if renewing:
            result["wasm_lease"] = wasm
            result["lease_expiry_heights"] = [current["expiry_height"], moved["expiry_height"]]
            result["effective_expiry_height"] = moved["effective_expiry_height"]
        return result
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        reader.join(timeout=2)


def smoke(checkout, wrong_owner, auction_args, auction_expected, *, holder_flow="transfer", lease_manifest=None):
    with TemporaryDirectory(prefix="yns-direct-transfer-smoke-") as directory, TemporaryFile() as errors:
        approval_path = Path(directory) / "approval.json"
        wallet = [sys.executable, str(Path(__file__).resolve()), "--node-fourthgraph", str(checkout),
                  "--fixture-wallet", "--approval", str(approval_path)]
        if wrong_owner:
            wallet.append("--wrong-owner")
        command = [sys.executable, str(ROOT / "fourthgraph/namespace/role_demo_direct_live.py"),
                   "--node-fourthgraph", str(checkout), "--wallet-command", shlex.join(wallet), *auction_args]
        lease_expected = None
        if lease_manifest is not None:
            manifest, digest = lease_manifest
            command.extend(("--lease-wasm-manifest", str(manifest), "--lease-wasm-sha256", digest))
            lease_expected = {"manifest_sha256": digest,
                              "module_sha256": json.loads(manifest.read_bytes())["module"]["sha256"]}
        if holder_flow != "transfer":
            command.extend(("--holder-flow", holder_flow))
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                              text=True, encoding="utf-8") as process:
            try:
                return exercise(process, approval_path, errors, wrong_owner, auction_expected,
                                holder_flow=holder_flow, lease_expected=lease_expected)
            except (AssertionError, KeyError, OSError, ValueError, subprocess.TimeoutExpired):
                errors.seek(0)
                print(errors.read().decode("utf-8", errors="replace"), file=sys.stderr, end="")
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node-fourthgraph", type=Path)
    parser.add_argument("--fixture-wallet", action="store_true", help="use the public regtest keys")
    parser.add_argument("--approval", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--wrong-owner", action="store_true", help="return a signature from the buyer instead")
    parser.add_argument("--holder-flow", choices=("transfer", "renew"), default="transfer")
    parser.add_argument("--lease-wasm-manifest", type=Path)
    parser.add_argument("--lease-wasm-sha256")
    add_auction_arguments(parser)
    args = parser.parse_args()
    if args.fixture_wallet:
        checkout = args.node_fourthgraph or Path(os.environ["YNS_DIRECT_FOURTHGRAPH"])
        fixture_wallet(checkout.resolve(strict=True), args.approval, args.wrong_owner)
    else:
        if args.node_fourthgraph is None:
            parser.error("--node-fourthgraph is required for the smoke test")
        auction_args, auction_expected = auction_arguments(parser, args)
        if (args.lease_wasm_manifest is None) != (args.lease_wasm_sha256 is None):
            parser.error("--lease-wasm-manifest and --lease-wasm-sha256 must be supplied together")
        if (args.holder_flow == "renew") != (args.lease_wasm_manifest is not None):
            parser.error("supply a Lease WASM manifest and digest with --holder-flow renew")
        lease = ((args.lease_wasm_manifest.resolve(strict=True), args.lease_wasm_sha256)
                 if args.lease_wasm_manifest is not None else None)
        print(json.dumps(smoke(args.node_fourthgraph.resolve(strict=True), args.wrong_owner,
                               auction_args, auction_expected, holder_flow=args.holder_flow, lease_manifest=lease),
                         sort_keys=True))


if __name__ == "__main__":
    main()
