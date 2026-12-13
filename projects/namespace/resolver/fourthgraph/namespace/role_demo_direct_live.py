#!/usr/bin/env python3
"""Interact with a live direct-pay delegation in isolated BSV regtest."""

import argparse
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import shlex
import signal
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace

from role_demo_direct_regtest import (
    HERE, ORIGINS, PACKER, QUERY, _host, _interrupt, _key, _submit,
    fixture_archive, pack_phase, reload_host,
)

from bsv_direct_lookup import DIRECT_RULES, direct_signed_authority, direct_verify
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_overlay_client import loopback_lookup, reconcile
from bsv_zone_io import decode, json_bytes, read_bounded
from role_demo_backend import SCHEMA, RoleDemo, serve
from role_demo_live_session import LiveRoleSession
from role_demo_live_wallet import authorize_renewal, authorize_transfer
from yns_offchain_wire import compressed_public_key, public_key_hash160, verify_authorization


class Finished(Exception):
    """The operator ended the isolated fixture."""


def emit(message):
    print(json_bytes(message).decode("ascii"), flush=True)


def read_action():
    raw = sys.stdin.buffer.readline(8193)
    if not raw:
        raise Finished
    if len(raw) > 8192:
        raise ValueError("demo action exceeds the input limit")
    request = decode(raw)
    if type(request) is not dict:
        raise ValueError("expected a demo action object")
    return request


def auction_receipt(exported, archive, auction):
    """Associate the producer's local WASM receipt with both verified auctions."""
    from namespace_project.direct_fixed_bid import tx

    operations = ("open", "bid", "settle")
    domains = ("mo", "pay.mo")
    expected = {"manifest_sha256": auction.host.digest, "module_sha256": auction.host.package["module"]["sha256"],
                "operations": list(operations), "domains": list(domains)}
    rows = exported.get("confirmed", ())
    names = [prefix + operation for prefix in ("", "child_") for operation in operations]
    if exported.get("wasm_auction") != expected or [row["operation"] for row in rows] != names:
        raise ValueError("the selected view lacks confirmed receipts for both approved WASM auctions")

    confirmed, checked_rows = {}, []
    for row in rows:
        event = archive["events"][row["operation"]]
        raw = bytes.fromhex(event["transaction_hex"])
        transaction = tx.Transaction.parse(raw)
        height = row["height"] - archive["checkpoint"]["height"] - 1
        headers = archive["headers"]
        if (not 0 <= height < len(headers)
                or tx.hash256(bytes.fromhex(headers[height]))[::-1].hex() != event["block_hash"]
                or (row["block"], row["txid"], row["transaction_bytes"], row["script_sig_bytes"]) != (
                    event["block_hash"], transaction.txid(), len(raw), [len(item.script) for item in transaction.inputs])):
            raise ValueError("WASM auction receipt differs from the confirmed transaction")
        confirmed[row["operation"]] = transaction
        checked_rows.append({key: row[key] for key in
                             ("operation", "height", "block", "txid", "transaction_bytes", "script_sig_bytes")})

    for side, prefix in (("parent", ""), ("child", "child_")):
        opening, bid, settlement = (confirmed[prefix + operation] for operation in operations)
        route = archive["routes"][side]
        if (route["settlement_outpoint"] != {"txid": settlement.txid(), "vout": 0}
                or [(item.txid, item.vout) for item in bid.inputs[:2]] != [(opening.txid_wire(), v) for v in (0, 1)]
                or [(item.txid, item.vout) for item in settlement.inputs[:2]] != [(bid.txid_wire(), v) for v in (0, 1)]):
            raise ValueError("WASM auction receipts do not match the selected delivery path")
    return expected | {"confirmed": checked_rows}


def run(checkout, wallet_command, wasm, producer, *, session=None, auction_manifest=None,
        lease_manifest=None, holder_flow="transfer"):
    # The application verifier uses its own pinned source in fresh subprocesses.
    reference = producer / "projects" / "namespace" / "reference"
    sys.path.insert(0, str(reference))
    from verify_direct_fixed_delegation_node import exercise, _read_child_records
    from verify_node import node

    auction = None
    if auction_manifest is not None:
        from namespace_project.direct_fixed_wasm import DirectAuctionWasm

        auction = DirectAuctionWasm(*auction_manifest)
        if getattr(auction, "open_rule", None) is None or "settle" not in auction.host.package["paths"]:
            raise ValueError("approved auction manifest must support OPEN, BID and SETTLE")

    renewing = holder_flow == "renew"
    after_holder = "child_live_renew" if renewing else "child_transfer"
    if renewing:
        if lease_manifest is None:
            raise ValueError("an approved Lease WASM package is required for the live renewal flow")
        from namespace_project.direct_fixed_bid import payments, tx
        from namespace_project.direct_fixed_lease import RENEWAL_CREDITS, RENEWAL_PRICE
        from namespace_project.direct_fixed_lease_wasm import DirectLeaseWasm
        from verify_direct_fixed_delivery_node import PROFILE
        from verify_direct_fixed_lifecycle_node import TRANSITION_FEE

        lease_wasm = DirectLeaseWasm(*lease_manifest)
        profile = decode(read_bounded(PROFILE, 64 * 1024))
        payment_script = payments.p2pkh_lock(bytes.fromhex(profile["prefix_payees"][0]))
    elif lease_manifest is not None:
        raise ValueError("the Lease WASM package is used by the live renewal flow")

    with TemporaryDirectory(prefix="yns-direct-live-") as directory, ExitStack() as lifetime:
        previous_handler = signal.signal(signal.SIGTERM, _interrupt)
        lifetime.callback(signal.signal, signal.SIGTERM, previous_handler)
        work = Path(directory)
        data = work / "node"
        data.mkdir()
        providers = {}
        current = None
        approved_renewal = None
        original_authorization = None
        now = {"time_low": 1004, "time_high": 1004}
        manifest = {"manifest": str(wasm.manifest), "manifest_sha256": wasm.manifest_sha256}
        holder = _key(12)
        public = compressed_public_key(holder)
        records = reference / "fixtures" / "direct-fixed-experiment" / "signed-child-records.json"

        def wallet(previous, candidate, index, digest):
            nonlocal approved_renewal
            if index != 0 or current is None:
                raise ValueError("unexpected owner input or missing approved view")
            chain, authority, funding, _ = current
            if renewing:
                if chain["view"]["height"] + 1 >= authority.effective_expiry_height:
                    raise ValueError("the fixture renewal must confirm within the current delegated Lease term")
                signature = authorize_renewal(
                    wallet_command, chain, candidate, previous, funding, digest,
                    bytes.fromhex(public), control_outpoint=authority.control_outpoint,
                    renewal_credits=RENEWAL_CREDITS, payment_sats=RENEWAL_PRICE,
                    payment_script=payment_script, funding_vout=11, fee_sats=TRANSITION_FEE,
                )
                approved_renewal = candidate.serialize()
                return signature
            return authorize_transfer(wallet_command, chain, candidate, previous, funding, digest,
                                      bytes.fromhex(public), control_outpoint=authority.control_outpoint)

        def observe(phase, export):
            nonlocal current, original_authorization
            if session is not None and phase == "child_transfer":
                session.confirm_transfer()
            stage = work / phase
            stage.mkdir()
            evidence, view = stage / "evidence.json", stage / "view.json"
            exported = export(evidence, view)
            approved_digest = sha256(read_bounded(view, 1024 * 1024)).hexdigest()
            admission = stage / "lease.beef"
            chain, payload = pack_phase(stage, approved_digest, checkout, phase, admission)
            chain = chain | {"fourthgraph": checkout}
            verified = direct_verify(wasm, chain, QUERY["name"], QUERY["kind"], payload)
            authority = direct_signed_authority(verified)
            expiry = verified["lease"]["expiry_height"]
            archive = (decode(read_bounded(evidence, 4 * 1024 * 1024))
                       if phase == "current" or renewing or auction is not None else None)
            receipt = auction_receipt(exported, archive, auction) if auction is not None else None
            lease_receipt = None
            if phase == "current":
                if authority.owner_hash160 != public_key_hash160(public):
                    raise ValueError("the authenticated starting holder differs from the fixture wallet")
                funding = bytes.fromhex(archive["events"]["child_root"]["transaction_hex"])
                current = chain, authority, funding, expiry
            else:
                if current is None:
                    raise ValueError("missing the approved pre-operation view")
                prior_chain, prior_authority, _, prior_expiry = current
                if (authority.control_outpoint == prior_authority.control_outpoint
                        or authority.round_id != prior_authority.round_id
                        or authority.parent_outpoint != prior_authority.parent_outpoint
                        or chain["view"]["height"] != prior_chain["view"]["height"] + 1):
                    raise ValueError("the confirmed owner operation did not deliver the expected successor")
                if renewing and (authority.owner_hash160 != prior_authority.owner_hash160
                                 or authority.zone_root != prior_authority.zone_root
                                 or expiry != prior_expiry + RENEWAL_CREDITS):
                    raise ValueError("renewal did not preserve the owner and Zone or credit the expected term")
                if renewing:
                    renewal = exported["holder_renewal"]
                    event = archive["events"][after_holder]
                    raw = bytes.fromhex(event["transaction_hex"])
                    signed = tx.Transaction.parse(raw)
                    unsigned = replace(signed, inputs=tuple(replace(item, script=b"") for item in signed.inputs))
                    if (unsigned.serialize() != approved_renewal
                            or (signed.txid(), event["block_hash"]) != (
                                authority.context["outpoint"]["txid"], authority.target)):
                        raise ValueError("the confirmed renewal differs from the wallet-approved transaction")
                    expected = {"manifest_sha256": lease_wasm.host.digest,
                                "module_sha256": lease_wasm.host.package["module"]["sha256"],
                                "confirmed": [renewal]}
                    confirmed = {
                        "operation": after_holder, "txid": signed.txid(), "block": authority.target,
                        "height": authority.height, "lease_expiry_height": expiry,
                        "inputs": [f"{item.txid[::-1].hex()}:{item.vout}" for item in signed.inputs],
                        "output_count": len(signed.outputs), "renewal_payment_sats": RENEWAL_PRICE,
                        "fee_sats": TRANSITION_FEE, "transaction_bytes": len(raw),
                        "script_sig_bytes": [len(item.script) for item in signed.inputs],
                    }
                    if (exported["wasm_lease"] != expected
                            or {field: renewal[field] for field in confirmed} != confirmed):
                        raise ValueError("WASM renewal receipt does not match the independently verified successor")
                    try:
                        verify_authorization(authority.policy_value, authority.context,
                                             authority.owner_hash160, original_authorization)
                    except ValueError as error:
                        if str(error) != "authorization does not match the authenticated policy and control outpoint":
                            raise
                    else:
                        raise ValueError("the old Zone authorization survived the renewed control outpoint")
                    lease_receipt = expected | {"confirmed": [confirmed]}

            provider_config = {k: v for k, v in chain.items() if k != "fourthgraph"}
            provider_config |= {"domain": "mo", **QUERY, "payload": payload,
                                "zone_store": {"fourthgraph": checkout, **manifest, **now, "store": "provider.sqlite"}}
            services = {}
            beef = admission.read_bytes().hex()
            for number, origin in enumerate(ORIGINS):
                path = work / f"provider-{number}"
                if origin in providers:
                    process, endpoint = providers[origin]
                    reload_host(process, path, provider_config)
                else:
                    process, endpoint = providers[origin] = _host(lifetime, path, provider_config)
                _submit(endpoint, beef, authority.context["outpoint"]["vout"])
                services[origin] = SignedOverlayBackend(provider_config, path)

            def publish(value, owner):
                source, *mirrors = ORIGINS
                archive = fixture_archive(wasm, authority, 1, value, owner=owner)
                receipt = services[source].run("import", {"archive": archive})
                if receipt["status"] not in ("accepted", "duplicate"):
                    raise ValueError("the source did not admit the signed Zone")

                def send(origin, question):
                    return loopback_lookup(providers[origin][1], question)

                for origin in mirrors:
                    mirror = services[origin]
                    result = reconcile(mirror, send, source)
                    if (result["status"] not in ("accepted", "duplicate")
                            or mirror.run("inventory", {}).get("reference") != receipt["reference"]):
                        raise ValueError(f"{origin} did not verify the published archive")
                return archive["authorization"]

            if phase == "current":
                original_authorization = publish("192.0.2.48", holder)
            demo = RoleDemo({"schema": SCHEMA, "chain_config": chain | manifest,
                             "providers": {origin: item[1] for origin, item in providers.items()},
                             **now, **QUERY, "watermark_dir": str(work)})
            for origin in providers:
                root = demo.apply({"role": "root", "action": "verify", "provider": origin})
                if root["status"] != "verified":
                    raise ValueError(f"{origin} did not prove the selected node view")
            if session is None:
                state = demo.state()
                message = {"event": "view", "phase": phase, "view_sha256": approved_digest, "view": state["view"],
                           "provider_endpoints": state["provider_endpoints"],
                           "control_outpoint": authority.control_outpoint, "owner_hash160": authority.owner_hash160,
                           "expiry_height": expiry, "effective_expiry_height": authority.effective_expiry_height}
                if receipt is not None:
                    message["wasm_auction"] = receipt
                if phase == "current":
                    message["holder_action"] = holder_flow
                if lease_receipt is not None:
                    message["wasm_lease"] = lease_receipt
                emit(message)
            else:
                session.present(demo, phase, authority.control_outpoint, wasm_auction=receipt)

            rebound = False
            while True:
                request = read_action() if session is None else session.next_action()
                if request == {"action": "stop"}:
                    raise Finished
                if phase == "current" and request.get("role") == "holder" and request.get("action") == holder_flow:
                    approval = {"role": "holder", "action": holder_flow}
                    if renewing:
                        approval |= {"target": authority.target, "control_outpoint": authority.control_outpoint}
                    if request == approval:
                        return
                    emit({"event": "action_rejected", "reason": "holder action differs from the approved view"})
                    continue
                if phase == after_holder and not rebound and request == {"role": "holder", "action": "republish"}:
                    value, owner = ("192.0.2.48", holder) if renewing else ("192.0.2.50", _key(13))
                    publish(value, owner)
                    rebound = True
                    if session is None:
                        emit({"event": "published", "control_outpoint": authority.control_outpoint,
                              "target": authority.target})
                    else:
                        session.present(demo, "published", authority.control_outpoint, wasm_auction=receipt)
                    continue
                try:
                    answer = demo.apply(request)
                except (ValueError, KeyError, TypeError) as error:
                    emit({"event": "action_rejected", "reason": str(error)[:256]})
                else:
                    emit({"event": "answer", "result": answer})

        try:
            with node(data) as (rpc, version):
                holder_options = ({"renew_child": True, "authorize_child_renew": wallet} if renewing
                                  else {"transfer_child": True, "authorize_child_transfer": wallet})
                if renewing:
                    holder_options["wasm_lease"] = lease_wasm
                exercise(rpc, version, zone_command=[sys.executable, str(PACKER), "zone-root"],
                         child_rules=bytes.fromhex(DIRECT_RULES), evidence=work / "evidence.json",
                         view_out=work / "view.json", signed_records=_read_child_records(records),
                         on_view=observe, **holder_options,
                         **({"wasm_auction": auction} if auction is not None else {}))
        except Finished:
            emit({"event": "stopped"})


def run_browser(port, checkout, wallet, wasm, producer, *, auction_manifest=None):
    session = LiveRoleSession(QUERY)
    with ExitStack() as stack:
        old_sigterm = signal.signal(signal.SIGTERM, _interrupt)
        stack.callback(signal.signal, signal.SIGTERM, old_sigterm)
        server = stack.enter_context(serve(session, port, page=HERE / "role_demo.html"))
        worker = Thread(target=server.serve_forever)
        worker.start()
        stack.callback(worker.join)
        stack.callback(server.shutdown)
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        try:
            run(checkout, wallet, wasm, producer, session=session, auction_manifest=auction_manifest)
        except (ValueError, RuntimeError, OSError, sqlite3.Error, subprocess.SubprocessError) as error:
            session.fail(error)
            Event().wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node-fourthgraph", type=Path, required=True,
                        help="local 4thGraph checkout containing the live namespace regtest fixture")
    parser.add_argument("--wallet-command", required=True, help="external fixture wallet program and arguments")
    parser.add_argument("--browser-port", type=int, help="serve the live roles at this loopback HTTP port")
    parser.add_argument("--auction-wasm-manifest", type=Path, help="approved 4thGraph auction package manifest")
    parser.add_argument("--auction-wasm-sha256", help="independently approved digest of the auction manifest")
    parser.add_argument("--lease-wasm-manifest", type=Path, help="approved 4thGraph direct Lease package manifest")
    parser.add_argument("--lease-wasm-sha256", help="independently approved digest of the Lease manifest")
    parser.add_argument("--holder-flow", choices=("transfer", "renew"), default="transfer",
                        help="operation requested by the holder in the live JSON CLI")
    args = parser.parse_args()
    if (args.auction_wasm_manifest is None) != (args.auction_wasm_sha256 is None):
        parser.error("--auction-wasm-manifest and --auction-wasm-sha256 must be supplied together")
    auction_manifest = None
    if args.auction_wasm_manifest is not None:
        auction_manifest = (args.auction_wasm_manifest.resolve(strict=True), args.auction_wasm_sha256)
    if (args.lease_wasm_manifest is None) != (args.lease_wasm_sha256 is None):
        parser.error("--lease-wasm-manifest and --lease-wasm-sha256 must be supplied together")
    lease_manifest = None
    if args.lease_wasm_manifest is not None:
        lease_manifest = (args.lease_wasm_manifest.resolve(strict=True), args.lease_wasm_sha256)
    if args.holder_flow == "renew" and (lease_manifest is None or args.browser_port is not None):
        parser.error("the renewal flow uses the JSON CLI and requires an approved Lease WASM package")
    if args.holder_flow != "renew" and lease_manifest is not None:
        parser.error("the Lease WASM package requires --holder-flow renew")
    if args.browser_port is not None and not 0 <= args.browser_port <= 65535:
        parser.error("browser port must be in 0..65535")
    wallet = shlex.split(args.wallet_command)
    if not wallet:
        parser.error("provide one external wallet command")
    needed = ("YNS_DIRECT_FOURTHGRAPH", "YNS_DIRECT_ZONE_MANIFEST", "YNS_DIRECT_ZONE_MANIFEST_SHA256",
              "YNS_OVERLAY_PACKAGE_DIR")
    if missing := [key for key in needed if not os.environ.get(key)]:
        parser.error("missing environment variables: " + ", ".join(missing))
    checkout, manifest, pin, _ = (os.environ[key] for key in needed)
    wasm = SimpleNamespace(manifest=Path(manifest).resolve(strict=True), manifest_sha256=pin)
    checkout = str(Path(checkout).resolve(strict=True))
    producer = args.node_fourthgraph.resolve(strict=True)
    try:
        if args.browser_port is None:
            run(checkout, wallet, wasm, producer, auction_manifest=auction_manifest,
                lease_manifest=lease_manifest, holder_flow=args.holder_flow)
        else:
            run_browser(args.browser_port, checkout, wallet, wasm, producer, auction_manifest=auction_manifest)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
