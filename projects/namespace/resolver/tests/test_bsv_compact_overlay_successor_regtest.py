"""Follow a native UPDATE and RENEW using the original compact auction proof."""

from base64 import b64decode, b64encode
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bsv_direct_compact import COMPACT_SCHEMA, COMPACT_SERVICE, CompactProvenance
from bsv_direct_lookup import DIRECT_PROFILE, DIRECT_RULES, LOOKUP_SCHEMA, direct_verify
from bsv_mosaic_yns_client import YnsClient
from bsv_node_view import LocalNodeView
from bsv_signed_overlay_client import loopback_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import decode, json_bytes, read_bounded, save_atomic, wasm_state
from research.live_direct_reorg_fixture import _selected
from test_bsv_compact_overlay_live_reorg import ENV as FIXTURE_ENV
from test_bsv_compact_overlay_live_reorg import OPEN_TXID, PRODUCER_REVISION, QUERY, SETTLE_TXID, STEPS, _inputs, _question
from test_bsv_direct_overlay_recovery_regtest import _applied_anchor
from test_bsv_signed_overlay_regtest import OLD, _host, approved_policy, view_binding
from yns_cache import CachePolicy
from yns_direct_bundle import compact_coverage, encode_bytes
from yns_direct_fixed_source import DIRECT_FIXED_REVISION
from yns_offchain_watermark import SnapshotWatermarks
from yns_online_policy import OnlinePolicy


UPDATED_VALUE = "192.0.2.46"


def _zone(wasm):
    records = [{"key": {"relative": "www", "kind": "A"}, "value": UPDATED_VALUE}]
    zone = bytes.fromhex(wasm_state(wasm, "zone_root", records=records)["zone"])
    opening = {
        proof: wasm_state(wasm, "prove_zone_record", records=records, key={"relative": relative, "kind": kind})
        for proof, relative, kind in (("proof", "www", "A"), ("policy", "@", "YNSOFFLINE"),
                                      ("cut", "www", "YNSDELEGATION"))
    }
    return zone, opening


def _native_fixture(wasm):
    # Keep producer-side imports in this process. The checked 4thGraph
    # verifier builds BEEF in a fresh process, independent of these APIs.
    from namespace_project._fixture import _key
    from namespace_project.direct_fixed_bid import tx
    from namespace_project.direct_fixed_evidence import _block_transactions
    from namespace_project.direct_fixed_source import compile_source
    from verify_direct_fixed_delivery_node import PROFILE, confirm, mine, regtest_address
    from verify_direct_fixed_lifecycle_node import _fund_lifecycle, confirm_transition
    from verify_node import node

    source, raw, coinbase = _inputs()
    transactions = {step: tx.Transaction.parse(body) for step, body in raw.items()}
    if ((transactions["open"].txid(), transactions["settle"].txid()) != (OPEN_TXID, SETTLE_TXID)
            or source["root_outpoint"] != {"txid": transactions["root"].txid(), "vout": 0}):
        raise ValueError("P1 transaction identities do not match the retained proof")
    params = decode(PROFILE.read_bytes())
    policy = compile_source(bytes.fromhex(params["chain_id"]), tuple(map(bytes.fromhex, params["prefix_payees"])),
                            price_floor=params["price_floor"])
    zone, new_opening = _zone(wasm)
    events, phases, transitions = {}, {}, {}
    core = {"profile": DIRECT_PROFILE, "rules": DIRECT_RULES, "chain": source["genesis"],
            "root_outpoint": source["root_outpoint"]}
    checkout = str(Path(os.environ["YNS_DIRECT_FOURTHGRAPH"]).resolve())

    with TemporaryDirectory(prefix="yns-compact-lease-successor-") as directory, node(Path(directory)) as (rpc, version):
        address = regtest_address(_key(1)[2])
        checkpoint = {"block_hash": mine(rpc, address, 101), "height": 101}
        first = bytes.fromhex(rpc("getblock", rpc("getblockhash", 1), 0))
        if first[80:] != b"\x01" + coinbase:
            raise ValueError("regtest genesis successor must contain the exact P1 funding coinbase")
        # The genuine raw P1 transactions already carry their signatures.
        from research.live_direct_reorg_fixture import _stdin_rpc
        from namespace_project.direct_fixed_evidence import confirmed_event

        def send_archived(step):
            txid = transactions[step].txid()
            if _stdin_rpc(rpc, "sendrawtransaction", raw[step].hex()) != txid:
                raise ValueError("node mined a different P1 transaction")
            block = mine(rpc, address)
            meta = json.loads(rpc("getblock", block, 1))
            events[step] = confirmed_event(rpc, raw[step], block, meta["tx"], txid)

        for step in STEPS[:-1]:
            send_archived(step)
        mine(rpc, address, 7)
        first_funding = _fund_lifecycle(transactions["root"], _key(7)[1])
        assert confirm(rpc, address, "before_funding", first_funding, (transactions["root"],), events=events)["height"] == 113
        send_archived("settle")

        def read_rpc(method, *args):
            raw_result = rpc(method, *(str(arg).lower() if type(arg) is bool else arg for arg in args))
            if method == "getblockchaininfo" or (method == "getblockheader" and args[1] is True):
                return json.loads(raw_result)
            return raw_result.strip()

        def utc():
            now = time()
            return now, now

        online = OnlinePolicy(clock=monotonic, utc=utc, max_view_age=300, max_utc_width=1, clock_slack=1)
        reader = LocalNodeView(policy=online, rpc=read_rpc, chain_config=core | {"fourthgraph": checkout},
                               checkpoint=checkpoint, readiness=lambda info: info["chain"] == "regtest")

        def snapshot(label, expected_height):
            reader.refresh()
            view, *_ = reader.approved_snapshot()
            assert (view["height"], view["target"]) == (expected_height, _selected(rpc)["target"])
            phases[label] = view

        snapshot("settle", 114)
        next_funding = _fund_lifecycle(first_funding, _key(7)[1])
        assert confirm(rpc, address, "suffix_funding", next_funding, (first_funding,), events=events)["height"] == 115
        snapshot("current", 115)
        update, transitions["update"] = confirm_transition(
            rpc, address, policy, transactions["settle"], first_funding, 0, action="update", signer=_key(5),
            settlement_height=114, events=events, zone=zone,
        )
        snapshot("update", 116)
        renewal, transitions["renew"] = confirm_transition(
            rpc, address, policy, update, next_funding, 2, action="renew", signer=_key(5),
            settlement_height=114, events=events,
        )
        snapshot("renew", 117)
        mine(rpc, address)
        snapshot("tip", 118)
        terminal = json.loads(rpc("gettxout", renewal.txid(), 0, "false"))
        assert (terminal["confirmations"], terminal["bestblock"]) == (2, phases["tip"]["target"])
        assert all(rpc("gettxout", txid, 0, "false") in ("", "null") for txid in (SETTLE_TXID, update.txid()))
        assert (transitions["update"]["lease_expiry_height"], transitions["renew"]["lease_expiry_height"]) == (134, 144)

        known = {tx.Transaction.parse(bytes.fromhex(event["transaction_hex"])).txid(): event["transaction_hex"]
                 for event in events.values()}
        blocks = []
        for height in range(114, 119):
            block_hash = rpc("getblockhash", height)
            meta = json.loads(rpc("getblock", block_hash, 1))
            blocks.append({"header_hex": rpc("getblockheader", block_hash, "false"),
                           "transactions": _block_transactions(rpc, meta["tx"], known)})
        transactions = transactions | {"before_funding": first_funding, "suffix_funding": next_funding,
                                       "update": update, "renew": renewal}
        txids = {step: parsed.txid() for step, parsed in transactions.items()}
        return {"core": core, "events": events, "phases": phases, "txids": txids, "blocks": blocks,
                "new_opening": new_opening, "node_version": version, "transitions": transitions}


def _pack():
    """Construct ordinary route and the exact confirmed external sponsors."""
    import yns_namespace
    from yns_beef import export_beef_v1
    from yns_gossip import ConfirmedEvents

    fixture = decode(sys.stdin.buffer.read(2 * 1024 * 1024))
    checkout = Path(os.environ["YNS_DIRECT_FOURTHGRAPH"]).resolve()
    events = fixture["events"]
    txids = fixture["txids"]
    yns_namespace.FOURTHGRAPH_REVISION = DIRECT_FIXED_REVISION
    result = {}
    with yns_namespace.approved_session(checkout):
        for label, records, head, blocks in (
            ("settle", fixture["old_opening"], "settle", fixture["blocks"][:1]),
            ("tip", fixture["new_opening"], "renew", fixture["blocks"][3:]),
        ):
            view = fixture["phases"][label]
            feed = ConfirmedEvents(view["checkpoint"], checkout)
            feed.register_branch(view["headers"], view["transaction_counts"], target=view["target"])
            names = STEPS if label == "settle" else tuple(events)
            for step in names:
                if feed.ingest(events[step])["txid"] != txids[step]:
                    raise ValueError("fixture event txid changed while producing BEEF")
            if label == "tip":
                for label_name, step in (("funding", "before_funding"), ("wrong_funding", "path_m")):
                    result[label_name] = encode_bytes(export_beef_v1(feed, target=view["target"], txids=[txids[step]]))
            beef = encode_bytes(export_beef_v1(feed, target=view["target"], txids=[txids[step] for step in names]))
            route = {"schema": LOOKUP_SCHEMA, "target": view["target"],
                     "path_txids": [txids["path_m"], txids["path_mo"]], "lease_outpoint": {"txid": txids[head], "vout": 0},
                     "beef_b64": beef, "blocks": compact_coverage(blocks, [events[head]]), "proof": records["proof"]}
            result[label] = {"profile": DIRECT_PROFILE, "route": route, "policy": records["policy"], "cut": records["cut"]}
    sys.stdout.buffer.write(json_bytes(result))


@unittest.skipUnless(os.getenv("YNS_TEST_COMPACT_OVERLAY_SUCCESSOR") == "1"
                     and all(os.getenv(key) for key in FIXTURE_ENV),
                     "requires Apple Container opt-in and pinned P1 proof, producer and resolver fixtures")
class CompactOverlaySuccessorTest(unittest.TestCase):
    def test_same_seal_follows_real_update_and_renew(self):
        from bsv_direct_compact import COMPACT_SUCCESSOR_SCHEMA

        producer = Path(os.environ["YNS_DIRECT_EXPORT_CHECKOUT"]).resolve()
        checkout = Path(os.environ["YNS_DIRECT_FOURTHGRAPH"]).resolve()
        for directory, revision in ((producer, PRODUCER_REVISION), (checkout, DIRECT_FIXED_REVISION)):
            git = lambda *args: subprocess.check_output(["git", "-C", str(directory), *args], text=True, timeout=10)
            self.assertEqual(git("rev-parse", "HEAD").strip(), revision)
            self.assertEqual(git("status", "--porcelain"), "")
        wasm = SimpleNamespace(manifest=Path(os.environ["YNS_DIRECT_ZONE_MANIFEST"]),
                               manifest_sha256=os.environ["YNS_DIRECT_ZONE_MANIFEST_SHA256"])
        pins = CompactProvenance(Path(os.environ["YNS_COMPACT_HOST"]), os.environ["YNS_COMPACT_HOST_SHA256"],
                                 os.environ["YNS_COMPACT_IMAGE_ID"])
        proof_dir = Path(os.environ["YNS_COMPACT_PROOF_DIR"])
        seal = read_bounded(Path(os.environ["YNS_COMPACT_P1_SEAL"]), 256)
        journal = read_bounded(proof_dir / "p1" / "expected.journal", 584)
        old_opening = decode(read_bounded(proof_dir / "zone-opening.json", 64 * 1024))
        self.assertEqual((len(seal), len(journal)), (256, 584))

        reference = producer / "projects/namespace/reference"
        with patch.object(sys, "path", [str(reference), *sys.path]):
            fixture = _native_fixture(wasm)
        packed = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--pack"],
                                input=json_bytes(fixture | {"old_opening": old_opening}), capture_output=True,
                                check=True, timeout=50)
        material = decode(packed.stdout)
        txids, phases, events, blocks = (fixture[key] for key in ("txids", "phases", "events", "blocks"))
        chains = {label: fixture["core"] | {"fourthgraph": str(checkout), "view": view}
                  for label, view in phases.items()}
        anchors = {}
        for step, height in (("open", 105), ("settle", 114)):
            event = events[step]
            count = phases["settle"]["transaction_counts"][event["block_hash"]]
            anchors[step] = {"txid": txids[step], "height": height, "block_hash": event["block_hash"],
                             "position": event["position"], "siblings": event["siblings"], "transaction_count": count}
        self.assertEqual(anchors["settle"]["position"], anchors["settle"]["transaction_count"] - 1)
        proof = {"receipt": b64encode(seal).decode("ascii"), "journal": b64encode(journal).decode("ascii"),
                 "anchors": anchors}

        def packet(label, opening, coverage, *, head=None):
            view = phases[label]
            evidence = {"schema": COMPACT_SCHEMA, "target": view["target"], "height": view["height"],
                        **proof, "opening": opening, "coverage": coverage}
            if head is not None:
                evidence.update(schema=COMPACT_SUCCESSOR_SCHEMA, lease_outpoint={"txid": txids[head], "vout": 0},
                                funding=material["funding"])
            return evidence

        delivery = packet("settle", old_opening, [])
        update = packet("update", fixture["new_opening"], compact_coverage(blocks[1:3], []), head="update")
        renewal = packet("tip", fixture["new_opening"], compact_coverage(blocks[1:], []), head="renew")

        def verify(label, evidence):
            return direct_verify(wasm, chains[label], QUERY["name"], QUERY["kind"], evidence, compact_provenance=pins)

        def record(label, evidence, txid, value, expiry):
            result = verify(label, evidence)
            self.assertEqual((result["status"], result.get("value")), ("record", value), result)
            self.assertEqual((result["lease"]["lease_outpoint"], result["lease"]["expiry_height"]),
                             ({"txid": txid, "vout": 0}, expiry))
            return result

        for label, evidence, head, value, expiry in (
            ("settle", delivery, "settle", "192.0.2.45", 134),
            ("current", packet("current", old_opening, blocks[1:2]), "settle", "192.0.2.45", 134),
            ("update", update, "update", UPDATED_VALUE, 134),
            ("tip", renewal, "renew", UPDATED_VALUE, 144),
        ):
            with self.subTest(label=label):
                answer = record(label, evidence, txids[head], value, expiry)
                if label in ("settle", "tip"):
                    ordinary = direct_verify(wasm, chains[label], QUERY["name"], QUERY["kind"], material[label])
                    self.assertEqual(answer, ordinary)

        truncated = [*renewal["coverage"]]
        update_block = truncated[1]
        self.assertEqual(len(update_block["transactions"]), 2)
        truncated[1] = update_block | {"transactions": update_block["transactions"][:1]}
        negatives = {
            "old_delivery_proof": packet("tip", old_opening, blocks[1:]),
            "old_terminal": renewal | {"lease_outpoint": update["lease_outpoint"]},
            "old_zone": renewal | {"opening": old_opening},
            "missing_coverage": renewal | {"coverage": renewal["coverage"][:-1]},
            "missing_transaction": renewal | {"coverage": truncated},
            "missing_funder": renewal | {"funding": None},
            "wrong_funder": renewal | {"funding": material["wrong_funding"]},
        }
        for label, evidence in negatives.items():
            with self.subTest(label=label):
                rejected = verify("tip", evidence)
                self.assertEqual(rejected["status"], "evidence_unavailable", rejected)
                self.assertNotIn("value", rejected)

        report = self._roundtrip(wasm, pins, chains, fixture["core"], material, delivery, renewal, phases["renew"])
        if destination := os.getenv("YNS_COMPACT_OVERLAY_SUCCESSOR_REPORT"):
            with Path(destination).open("xb") as output:
                record = {"scope": "isolated native BSV regtest and loopback Overlay",
                          "node_version": fixture["node_version"], "verifier_sha": DIRECT_FIXED_REVISION,
                          "seal_sha256": sha256(seal).hexdigest(), "journal_sha256": sha256(journal).hexdigest(),
                          "image_id": pins.image_id, "txids": txids, "transitions": fixture["transitions"],
                          "negatives": list(negatives), "lookups": report}
                output.write(json_bytes(record) + b"\n")

    def _roundtrip(self, wasm, pins, chains, core, material, delivery, renewal, renewal_view):
        measurements = {}
        with TemporaryDirectory(prefix="yns-overlay-native-successor-") as directory, ExitStack() as stack:
            work = Path(directory)
            sidecar = work / "compact.json"
            providers = {label: core | {"domain": "mo", **QUERY, "view": chains[label]["view"], "payload": material[label]}
                         for label in ("settle", "tip")}

            def lookup(endpoint, chain, evidence, phase, value):
                save_atomic(sidecar, json_bytes(evidence))
                attempts = []

                def send(origin, question):
                    self.assertEqual((origin, question["service"]), (OLD, COMPACT_SERVICE))
                    reply = loopback_lookup(endpoint, question)
                    self.assertEqual(reply["compactProof"], evidence)
                    attempts.append(reply)
                    return reply

                client = YnsClient(wasm, send=send, allowed_origins=[OLD], ns_cache=NSCache(),
                                   watermarks=SnapshotWatermarks(work / f"{phase}.sqlite"),
                                   cache_policy=CachePolicy(30, 5, 30), online_policy=approved_policy(chain),
                                   compact_provenance=pins)
                answer = client.resolve(QUERY, chain_config=chain)
                point = evidence.get("lease_outpoint", {"txid": SETTLE_TXID, "vout": 0})
                self.assertEqual((answer["status"], answer["value"], answer["control_outpoint"], answer["target"]),
                                 ("record", value, f"{point['txid']}:{point['vout']}", chain["view"]["target"]))
                self.assertEqual(len(attempts), 1)
                self.assertEqual(client.resolve(QUERY, chain_config=chain)["ns_source"], "cache")
                self.assertEqual(len(attempts), 1)
                reply = attempts[0]
                measurements[phase] = {"request_bytes": reply["requestBytes"], "response_bytes": reply["responseBytes"],
                                       "packet_json_bytes": len(json_bytes(evidence)),
                                       "coverage_json_bytes": len(json_bytes(evidence["coverage"])),
                                       "external_funding_bytes": len(b64decode(evidence["funding"])) if evidence.get("funding") else 0,
                                       "approved_view_json_bytes": len(json_bytes(chain["view"])),
                                       "ordinary_payload_json_bytes": len(json_bytes(providers["settle" if phase == "delivery" else "tip"]["payload"])),
                                       "warm_lookup_bytes": 0, "answer": answer}

            with patch.dict(os.environ, YNS_OVERLAY_COMPACT_EVIDENCE=str(sidecar)):
                _, endpoint = _host(stack, work / "static", providers["settle"])
            lookup(endpoint, chains["settle"], delivery, "delivery", "192.0.2.45")
            lookup(endpoint, chains["tip"], renewal, "renewed", UPDATED_VALUE)

            approval, stage = work / "approval.json", work / "stage.json"
            save_atomic(approval, json_bytes(chains["tip"]["view"]))
            with patch.dict(os.environ, {"YNS_OVERLAY_RECOVERY_VIEW": str(approval),
                                         "YNS_OVERLAY_RECOVERY_STAGE": str(stage), "YNS_OVERLAY_LIVE_APPROVAL": "0",
                                         "YNS_OVERLAY_COMPACT_EVIDENCE": str(sidecar)}):
                _, managed = _host(stack, work / "managed", providers["tip"])
            point = renewal["lease_outpoint"]
            anchor = _applied_anchor(work / "managed" / "overlay.sqlite", f"{point['txid']}:{point['vout']}")
            self.assertEqual(anchor, (1, renewal_view["height"], renewal_view["target"]))
            lookup(managed, chains["tip"], renewal, "managed_renewed", UPDATED_VALUE)
            wrong_point = renewal | {"lease_outpoint": {"txid": SETTLE_TXID, "vout": 0}}
            save_atomic(sidecar, json_bytes(wrong_point))
            self.assertIsNone(loopback_lookup(managed, _question(chains["tip"]))["compactProof"])
        return measurements


if __name__ == "__main__":
    if sys.argv[1:] == ["--pack"]:
        _pack()
    else:
        unittest.main()
