"""Reuse one real compact Lease proof across a competing BSV regtest branch."""

from base64 import b64decode, b64encode
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bsv_direct_compact import COMPACT_SCHEMA, COMPACT_SERVICE, CompactProvenance
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, LOOKUP_SCHEMA, direct_verify
from bsv_mosaic_yns_client import YnsClient
from bsv_node_view import LocalNodeView
from bsv_overlay_node_approval import NodeApprovalPublisher, read_overlay_approval
from bsv_signed_overlay_client import loopback_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import decode, json_bytes, read_bounded, save_atomic
from research.live_direct_reorg_fixture import _seed_fork, _selected, _stdin_rpc
from research.replay_direct_auction_matrix import VIEW_SCHEMA
from test_bsv_direct_overlay_recovery_regtest import DRIVER, _applied_anchor, _wait_event
from test_bsv_signed_overlay_regtest import MIRROR, OLD, _host, _stop, _submit, view_binding
from yns_cache import CachePolicy
from yns_direct_fixed_source import DIRECT_FIXED_REVISION
from yns_offchain_watermark import SnapshotWatermarks
from yns_online_policy import OnlinePolicy, OnlinePolicyError


ENV = (
    "YNS_COMPACT_MATRIX", "YNS_COMPACT_P1_EVENTS_SHA256", "YNS_COMPACT_P1_VIEW_SHA256",
    "YNS_COMPACT_P1_SEAL", "YNS_COMPACT_PROOF_DIR", "YNS_COMPACT_HOST", "YNS_COMPACT_HOST_SHA256",
    "YNS_COMPACT_IMAGE_ID", "YNS_DIRECT_EXPORT_CHECKOUT", "YNS_DIRECT_FOURTHGRAPH", "YNS_DIRECT_ZONE_MANIFEST",
    "YNS_DIRECT_ZONE_MANIFEST_SHA256", "YNS_OVERLAY_PACKAGE_DIR",
)
PRODUCER_REVISION = "bfb5fb3db9a1fe79d1fafd5db995a41aad5dc2b6"
SETTLE_TXID = "f08234c2f732012f241673cdf3892b03aa4f23cfaacefffd4c53995881417e8a"
OPEN_TXID = "021dcdf4e14875aab9197772eec96de3596b9f29b0d8730b11d355ac8ad1ea0d"
QUERY = {"name": "www.mo", "kind": "A"}
STEPS = ("root", "path_m", "path_mo", "open", "settle")


def _pinned(path, digest, limit=1024 * 1024):
    raw = read_bounded(path, limit)
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"fixture digest mismatch for {path}")
    return raw


def _block_hash(raw):
    return sha256(sha256(raw[:80]).digest()).digest()[::-1].hex()


def _inputs():
    matrix = Path(os.environ["YNS_COMPACT_MATRIX"]) / "1"
    view = decode(_pinned(matrix / "view.json", os.environ["YNS_COMPACT_P1_VIEW_SHA256"]))
    if view["schema"] != VIEW_SCHEMA or view["views"]["settlement"]["height"] != 112:
        raise ValueError("expected the approved P1 matrix settlement")
    raw = _pinned(matrix / "events.ndjson", os.environ["YNS_COMPACT_P1_EVENTS_SHA256"])
    events = [decode(row) for row in raw.splitlines()]
    if tuple(event["operation"] for event in events) != STEPS:
        raise ValueError("expected exactly the five archived P1 events")

    coinbase = bytes.fromhex(read_bounded(matrix / "funding-coinbase.hex", 4096).decode("ascii"))
    return view, {event["operation"]: bytes.fromhex(event["transaction_hex"]) for event in events}, coinbase


def _approved_bootstrap(genesis, coinbase):
    path = os.getenv("YNS_COMPACT_REORG_BOOTSTRAP")
    digest = os.getenv("YNS_COMPACT_REORG_BOOTSTRAP_SHA256")
    if bool(path) != bool(digest):
        raise ValueError("provide both the bootstrap directory and its approved manifest digest")
    if not path:
        return []
    bootstrap = Path(path)
    manifest = decode(_pinned(bootstrap / "manifest.json", digest))
    if manifest["schema"] != "yns.regtest-update-bootstrap/1" or manifest["genesis"] != genesis:
        raise ValueError("bootstrap is for a different regtest chain")
    blocks, previous = [], genesis
    for height, row in enumerate(manifest["blocks"][:101], start=1):
        filename = f"{height:06d}.blk"
        if row["height"] != height or row["file"] != filename:
            raise ValueError("invalid bootstrap block order")
        block = _pinned(bootstrap / "blocks" / filename, row["sha256"])
        if (len(block) < 81 or len(block) != row["bytes"] or row["hash"] != _block_hash(block)
                or block[4:36][::-1].hex() != previous):
            raise ValueError("bootstrap block metadata or previous hash does not match")
        previous = row["hash"]
        blocks.append(block)
    if len(blocks) != 101 or blocks[0][80:] != b"\x01" + coinbase:
        raise ValueError("bootstrap must mature the exact P1 funding coinbase")
    return blocks


def _pack_confirmed_route():
    # Run in a separate process so the pinned reader never shares the 4thGraph
    # module cache with the fixture producer.
    import yns_namespace
    from yns_beef import export_beef_v1
    from yns_direct_bundle import compact_coverage, encode_bytes
    from yns_gossip import ConfirmedEvents

    request = decode(sys.stdin.buffer.read(1024 * 1024))
    checkout = Path(os.environ["YNS_DIRECT_FOURTHGRAPH"]).resolve()
    view, events, opening = (request[key] for key in ("view", "events", "opening"))
    yns_namespace.FOURTHGRAPH_REVISION = DIRECT_FIXED_REVISION
    with yns_namespace.approved_session(checkout):
        feed = ConfirmedEvents(view["checkpoint"], checkout)
        feed.register_branch(view["headers"], view["transaction_counts"], target=view["target"])
        ids = {step: feed.ingest(events[step])["txid"] for step in STEPS}
        beef = export_beef_v1(feed, target=view["target"], txids=list(ids.values()))
        coverage = compact_coverage(request["blocks"], [events["settle"]])
    route = {"schema": LOOKUP_SCHEMA, "target": view["target"],
             "path_txids": [ids["path_m"], ids["path_mo"]],
             "lease_outpoint": {"txid": ids["settle"], "vout": 0},
             "beef_b64": encode_bytes(beef), "blocks": coverage, "proof": opening["proof"]}
    sys.stdout.buffer.write(json_bytes({"profile": DIRECT_PROFILE, "policy": opening["policy"],
                                       "cut": opening["cut"], "route": route}))


def _question(chain):
    return {"service": COMPACT_SERVICE, "query": {
        **QUERY, "target": chain["view"]["target"], "height": chain["view"]["height"],
        "root_outpoint": chain["root_outpoint"], "chain": chain["chain"], "rules": chain["rules"]}}


@unittest.skipUnless(os.getenv("YNS_TEST_LIVE_COMPACT_OVERLAY_REORG") == "1" and all(os.getenv(key) for key in ENV),
                     "requires Apple Container opt-in and pinned P1 proof, producer and resolver fixtures")
class CompactOverlayLiveReorg(unittest.TestCase):
    def test_reorg_revokes_and_reanchors_same_p1_proof(self):
        producer = Path(os.environ["YNS_DIRECT_EXPORT_CHECKOUT"]).resolve()
        checkout = Path(os.environ["YNS_DIRECT_FOURTHGRAPH"]).resolve()
        for directory, revision in ((producer, PRODUCER_REVISION), (checkout, DIRECT_FIXED_REVISION)):
            result = subprocess.run(["git", "-C", str(directory), "rev-parse", "HEAD"],
                                    check=True, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.stdout.strip(), revision)
            status = subprocess.run(["git", "-C", str(directory), "status", "--porcelain"],
                                    check=True, capture_output=True, text=True, timeout=10)
            self.assertEqual(status.stdout, "", f"use a clean checkout of {revision}")
        source, raw_events, coinbase = _inputs()
        reference = producer / "projects" / "namespace" / "reference"
        with patch.object(sys, "path", [str(reference), *sys.path]):
            self._exercise(source, raw_events, coinbase, checkout)

    def _exercise(self, source, raw_events, coinbase, checkout):
        from namespace_project._fixture import _key
        from namespace_project.direct_fixed_bid import tx
        from namespace_project.direct_fixed_evidence import _block_transactions, confirmed_event
        from verify_direct_fixed_delivery_node import mine, regtest_address
        from verify_node import node

        transactions = {step: tx.Transaction.parse(raw) for step, raw in raw_events.items()}
        txids = {step: parsed.txid() for step, parsed in transactions.items()}
        self.assertEqual(source["root_outpoint"], {"txid": txids["root"], "vout": 0})
        self.assertEqual((txids["open"], txids["settle"]), (OPEN_TXID, SETTLE_TXID))
        funding = tx.Transaction.parse(coinbase)
        self.assertIn(funding.txid_wire(), [item.txid for item in transactions["root"].inputs])
        seed = _approved_bootstrap(source["genesis"], coinbase)
        proof = Path(os.environ["YNS_COMPACT_PROOF_DIR"])
        seal = read_bounded(Path(os.environ["YNS_COMPACT_P1_SEAL"]), 256)
        journal = read_bounded(proof / "p1" / "expected.journal", 584)
        opening = decode(read_bounded(proof / "zone-opening.json", 64 * 1024))
        self.assertEqual((len(seal), len(journal)), (256, 584))
        pins = CompactProvenance(Path(os.environ["YNS_COMPACT_HOST"]), os.environ["YNS_COMPACT_HOST_SHA256"],
                                 os.environ["YNS_COMPACT_IMAGE_ID"])
        wasm = SimpleNamespace(manifest=Path(os.environ["YNS_DIRECT_ZONE_MANIFEST"]),
                               manifest_sha256=os.environ["YNS_DIRECT_ZONE_MANIFEST_SHA256"])
        core = {"profile": DIRECT_PROFILE, "rules": DIRECT_RULES, "chain": source["genesis"],
                "root_outpoint": source["root_outpoint"]}
        outpoint = f"{SETTLE_TXID}:0"
        observations, traffic = {}, []

        with TemporaryDirectory(prefix="yns-compact-live-reorg-") as temp, ExitStack() as stack:
            work = Path(temp)
            primary = work / "primary"
            primary.mkdir()
            approval, stage, sidecar = (work / name for name in ("approval.json", "stage.json", "compact.json"))
            recipient, fresh = work / "recipient", work / "mirror"
            env = {"YNS_OVERLAY_LIVE_APPROVAL": "1", "YNS_OVERLAY_RECOVERY_VIEW": str(approval),
                   "YNS_OVERLAY_RECOVERY_STAGE": str(stage), "YNS_OVERLAY_COMPACT_EVIDENCE": str(sidecar)}

            with node(primary) as (rpc, version):
                address, fork_miner = (regtest_address(_key(index)[2]) for index in (1, 2))
                self.assertEqual(rpc("getblockhash", 0), source["genesis"])
                if seed:
                    for raw in seed:
                        self.assertIn(_stdin_rpc(rpc, "submitblock", raw.hex()), ("", "null"))
                    self.assertEqual(rpc("getbestblockhash"), _block_hash(seed[-1]))
                else:
                    mine(rpc, address, 101)
                self.assertEqual(_selected(rpc)["height"], 101)
                first_block = bytes.fromhex(rpc("getblock", rpc("getblockhash", 1), 0))
                self.assertEqual(first_block[80:], b"\x01" + coinbase, "regtest needs the exact P1 funding coinbase")
                checkpoint = {"block_hash": rpc("getbestblockhash"), "height": 101}
                events = {}

                def confirm(step, miner, *, submit=True):
                    txid, raw = txids[step], raw_events[step]
                    if submit:
                        self.assertEqual(_stdin_rpc(rpc, "sendrawtransaction", raw.hex()), txid)
                    target = mine(rpc, miner)
                    block = json.loads(rpc("getblock", target, 1))
                    events[step] = confirmed_event(rpc, raw, target, block["tx"], txid)
                    return block

                for step in STEPS[:-1]:
                    confirm(step, address)
                mine(rpc, address, 6)
                common = _selected(rpc)
                self.assertEqual(common["height"], 111)
                competing = work / "competing"
                competing.mkdir()
                with node(competing) as (fork, _):
                    _seed_fork(rpc, fork, common)
                    mine(fork, fork_miner, 2)
                    alternate = _selected(fork)
                    fork_blocks = [fork("getblock", fork("getblockhash", height), 0) for height in (112, 113)]

                old_block = confirm("settle", address)
                original = _selected(rpc)
                self.assertEqual(original["height"], 112)

                # Keep the cache fresh by its own clock while changing the
                # actual node view. The Overlay approval lease uses wall time.
                policy = OnlinePolicy(clock=lambda: 0, utc=lambda: (1004, 1004), max_view_age=300,
                                      max_utc_width=0, clock_slack=0)
                probe_fence = False

                def local_rpc(method, *args):
                    nonlocal probe_fence
                    if probe_fence and method == "getblockhash":
                        with self.assertRaises(OnlinePolicyError):
                            policy.finish(old_ticket)
                        self.assertIsNone(loopback_lookup(endpoint, _question(old_chain))["compactProof"])
                        observations["tip_change_fence"] = {"old_ticket_revoked": True, "old_packet_served": False}
                        probe_fence = False
                    raw = rpc(method, *(str(arg).lower() if type(arg) is bool else arg for arg in args))
                    if method == "getblockchaininfo" or (method == "getblockheader" and args[1] is True):
                        return json.loads(raw)
                    return raw.strip()

                adapter = LocalNodeView(policy=policy, rpc=local_rpc, chain_config=core | {"fourthgraph": str(checkout)},
                                        checkpoint=checkpoint, readiness=lambda info: info["chain"] == "regtest"
                                        and not info.get("initialblockdownload", False))
                publisher = NodeApprovalPublisher(adapter, approval, lease_ms=60_000)

                def approve(selection):
                    self.assertEqual(publisher.poll(), {"status": "approved", "target": selection["target"],
                                                        "height": selection["height"]})
                    return core | {"view": read_overlay_approval(approval)[0], "fourthgraph": str(checkout)}

                def verify(chain, packet):
                    return direct_verify(wasm, chain, QUERY["name"], QUERY["kind"], packet, compact_provenance=pins)

                def materials(chain, block, expiry):
                    view = chain["view"]
                    anchors = {}
                    for step, height in (("open", 105), ("settle", view["height"])):
                        event = events[step]
                        anchors[step] = {"txid": txids[step], "height": height, "block_hash": event["block_hash"],
                                         "position": event["position"], "siblings": event["siblings"],
                                         "transaction_count": view["transaction_counts"][event["block_hash"]]}
                    settle = anchors["settle"]
                    self.assertEqual(settle["block_hash"], view["target"])
                    self.assertEqual(settle["position"], settle["transaction_count"] - 1)
                    packet = {"schema": COMPACT_SCHEMA, "target": view["target"], "height": view["height"],
                              "receipt": b64encode(seal).decode("ascii"), "journal": b64encode(journal).decode("ascii"),
                              "anchors": anchors, "opening": opening, "coverage": []}
                    known = {txid: raw_events[step].hex() for step, txid in txids.items()}
                    blocks = [{"header_hex": rpc("getblockheader", view["target"], "false"),
                               "transactions": _block_transactions(rpc, block["tx"], known)}]
                    packed = subprocess.run(
                        [sys.executable, "-B", str(Path(__file__).resolve()), "--pack-confirmed-route"],
                        input=json_bytes({"view": view, "events": events, "blocks": blocks, "opening": opening}),
                        check=True, capture_output=True, timeout=50,
                    )
                    payload = decode(packed.stdout)
                    result = verify(chain, packet)
                    self.assertEqual(result, direct_verify(wasm, chain, QUERY["name"], QUERY["kind"], payload))
                    self.assertEqual((result["status"], result["lease"]["expiry_height"]), ("record", expiry))
                    return core | {"domain": "mo", **QUERY, "view": view, "payload": payload}, packet

                def send(_origin, question):
                    reply = loopback_lookup(endpoint, question)
                    traffic.append({"service": question["service"], "target": question["query"]["target"],
                                    "request_bytes": reply["requestBytes"], "response_bytes": reply["responseBytes"]})
                    return reply

                def client(database):
                    return YnsClient(wasm, send=send, allowed_origins=[OLD], ns_cache=NSCache(),
                                     watermarks=SnapshotWatermarks(work / database),
                                     cache_policy=CachePolicy(600, 5, 600), online_policy=policy,
                                     compact_provenance=pins)

                def check_answer(answer, selection):
                    self.assertEqual((answer["status"], answer["target"], answer["height"], answer.get("value"),
                                      answer.get("control_outpoint")),
                                     ("record", selection["target"], selection["height"], "192.0.2.45", outpoint))

                def reject_old_anchor(chain, packet):
                    stale = packet | {"target": chain["view"]["target"], "height": chain["view"]["height"]}
                    rejected = verify(chain, stale)
                    self.assertEqual(rejected["status"], "evidence_unavailable")
                    self.assertNotIn("value", rejected)

                old_chain = approve(original)
                old_config, old_packet = materials(old_chain, old_block, 132)
                save_atomic(sidecar, json_bytes(old_packet))
                with patch.dict(os.environ, env):
                    receiver, endpoint = _host(stack, recipient, old_config)
                host_log, host_error = recipient / "host.stdout", recipient / "host.stderr"
                database = recipient / "overlay.sqlite"
                self.assertEqual(_applied_anchor(database, outpoint), (1, 112, original["target"]))
                resolver = client("existing.sqlite")
                first = adapter.resolve(resolver, QUERY)
                check_answer(first, original)
                self.assertEqual([lookup["service"] for lookup in traffic], [COMPACT_SERVICE])
                observations["original"] = {"node": original, "answer": first, "expiry_height": 132,
                                            "merkle_root": old_block["merkleroot"], "traffic": traffic.copy(),
                                            "approved_view_json_bytes": len(json_bytes(old_chain["view"]))}
                traffic.clear()
                self.assertEqual(adapter.resolve(resolver, QUERY)["ns_source"], "cache")
                self.assertEqual(traffic, [])
                observations["original"]["warm_lookup_body_bytes"] = 0
                old_ticket, _ = policy.begin(view_binding(old_chain))

                for height, raw in enumerate(fork_blocks, start=112):
                    outcome = _stdin_rpc(rpc, "submitblock", raw)
                    if height == 112 and outcome == "inconclusive":
                        side = json.loads(rpc("getblockheader", _block_hash(bytes.fromhex(raw)), "true"))
                        self.assertEqual((side["confirmations"], _selected(rpc)), (-1, original))
                    else:
                        self.assertIn(outcome, ("", "null"))
                disconnected = _selected(rpc)
                self.assertEqual((disconnected["height"], disconnected), (113, alternate))
                self.assertGreater(int(disconnected["chainwork"], 16), int(original["chainwork"], 16))
                self.assertEqual(json.loads(rpc("getblockheader", original["target"], "true"))["confirmations"], -1)
                self.assertIn(rpc("gettxout", SETTLE_TXID, 0, "false"), ("", "null"))
                probe_fence = True
                disconnected_chain = approve(disconnected)
                self.assertIn("tip_change_fence", observations)
                absent = adapter.resolve(resolver, QUERY)
                self.assertEqual((absent["status"], absent["target"]), ("evidence_unavailable", disconnected["target"]))
                self.assertNotIn("value", absent)
                reject_old_anchor(disconnected_chain, old_packet)
                observations["disconnected"] = {"node": disconnected, "answer": absent, "old_anchor_rejected": True,
                                                "traffic": traffic.copy()}
                traffic.clear()

                mempool = json.loads(rpc("getrawmempool"))
                new_block = confirm("settle", fork_miner, submit=SETTLE_TXID not in mempool)
                reconfirmed = _selected(rpc)
                self.assertEqual(reconfirmed["height"], 114)
                self.assertNotEqual(new_block["merkleroot"], old_block["merkleroot"])
                self.assertEqual(events["settle"]["transaction_hex"], raw_events["settle"].hex())
                self.assertEqual(json.loads(rpc("gettxout", SETTLE_TXID, 0, "false"))["confirmations"], 1)
                new_chain = approve(reconfirmed)
                new_config, new_packet = materials(new_chain, new_block, 134)
                for field in ("receipt", "journal", "opening"):
                    self.assertEqual(new_packet[field], old_packet[field])
                self.assertEqual(new_packet["anchors"]["open"], old_packet["anchors"]["open"])
                self.assertNotEqual(new_packet["anchors"]["settle"], old_packet["anchors"]["settle"])
                reject_old_anchor(new_chain, old_packet)
                save_atomic(sidecar, json_bytes(new_packet))
                self.assertEqual(_applied_anchor(database, outpoint), (1, 112, original["target"]))
                self.assertIsNone(loopback_lookup(endpoint, _question(new_chain))["compactProof"])

                mirror, mirror_endpoint = _host(stack, fresh, new_config)
                route = new_config["payload"]["route"]
                admission = b64decode(route["beef_b64"], validate=True).hex()
                self.assertEqual(_submit(mirror_endpoint, admission)["outputsToAdmit"], [0])
                sources = work / "sources.json"
                save_atomic(sources, json_bytes({MIRROR: mirror_endpoint}))
                driver_log, driver_error = work / "recovery.stdout", work / "recovery.stderr"
                driver = subprocess.Popen(
                    [sys.executable, str(DRIVER), str(recipient / "provider.json"), str(stage),
                     str(approval), str(sources), "--interval", "0.5"],
                    stdout=stack.enter_context(driver_log.open("wb")),
                    stderr=stack.enter_context(driver_error.open("wb")),
                )
                stack.callback(_stop, driver)
                target = reconfirmed["target"]
                outcome = _wait_event(driver, driver_log, driver_error, status="staged", target=target)
                self.assertEqual(outcome["route"]["origin"], MIRROR)
                _wait_event(receiver, host_log, host_error, status="view_activated", target=target)
                self.assertEqual(_applied_anchor(database, outpoint), (1, 114, target))
                _stop(mirror)
                recovered = adapter.resolve(client("cold.sqlite"), QUERY)
                check_answer(recovered, reconfirmed)
                self.assertEqual([lookup["service"] for lookup in traffic], [COMPACT_SERVICE])
                observations["reconfirmed"] = {"node": reconfirmed, "answer": recovered, "expiry_height": 134,
                                              "merkle_root": new_block["merkleroot"], "traffic": traffic.copy(),
                                              "approved_view_json_bytes": len(json_bytes(new_chain["view"])),
                                              "sidecar_refused_before_admission": True, "recovery": outcome,
                                              "durable_anchor": [1, 114, target]}

        if report := os.getenv("YNS_COMPACT_OVERLAY_LIVE_REORG_REPORT"):
            data = {"scope": "isolated BSV regtest with managed and mirror loopback Overlays",
                    "node_version": version, "producer_sha": PRODUCER_REVISION, "verifier_sha": DIRECT_FIXED_REVISION,
                    "bootstrap": "approved_archive" if seed else "fresh_mining",
                    "lease_outpoint": outpoint, "proof_sha256": sha256(seal).hexdigest(),
                    "journal_sha256": sha256(journal).hexdigest(), "image_id": pins.image_id,
                    "observations": observations}
            with Path(report).open("xb") as output:
                output.write(json_bytes(data) + b"\n")


if __name__ == "__main__":
    if sys.argv[1:] == ["--pack-confirmed-route"]:
        _pack_confirmed_route()
    else:
        unittest.main()
