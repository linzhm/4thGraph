"""Resolve DNS/1 through the normal Overlay and client using mined Lease states."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from test_bsv_signed_overlay_regtest import DOMAIN, NAME, NEW, OLD, REQUIRED, _host, _key, _submit, approved_policy
from test_bsv_unified_overlay_regtest import _config
from bsv_mosaic_yns_client import YnsClient
from bsv_signed_overlay_client import loopback_lookup
from bsv_signed_zone_discovery import NSCache
from bsv_zone_io import wasm_state
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_offchain_wire import compressed_public_key, make_policy
from yns_online_policy import OnlinePolicyError
from zone_regtest import run


def rrset(relative, kind, *rdata):
    return {"relative": relative, "rrset": {"kind": kind, "ttl": 60, "rdata": list(rdata)}}


@unittest.skipUnless(os.getenv("YNS_OVERLAY_PACKAGE_DIR") and all(os.getenv(name) for name in REQUIRED),
                     "provide approved packages and BSV regtest assets")
class DnsOverlayRegtest(unittest.TestCase):
    def test_onchain_dns_proofs_and_explicit_profile(self):
        checkout, binary, manifest = (Path(os.environ[name]).resolve() for name in REQUIRED[:3])
        wasm = SimpleNamespace(manifest=manifest, manifest_sha256=os.environ[REQUIRED[3]])
        child = [rrset("api", "A", "c000023a", "c0000239"),
                 rrset("api", "AAAA", "20010db8000000000000000000000001"),
                 rrset("alias", "CNAME", "0361706903706179026d6f00"),
                 rrset("leaf.branch", "A", "c000023b")]
        parent = [rrset("api.pay", "A", "c000020a"), rrset("missing.pay", "A", "c000020a")]
        child_commitment = wasm_state(wasm, "dns_zone_commitment", rrsets=child)
        parent_commitment = wasm_state(wasm, "dns_zone_commitment", rrsets=parent)
        policy = make_policy(agent_pubkey=compressed_public_key(_key(34)), not_before=1000,
                             policy_not_after=1050, max_record_lifetime=30, max_advertised_ttl=20,
                             record_types=["A"])
        with TemporaryDirectory(prefix="yns-dns-overlay-") as directory, ExitStack() as stack:
            work = Path(directory)
            node = work / "node"
            node.mkdir()
            history = run(checkout, binary, node, child_static_a="192.0.2.56", child_bid=True,
                          child_successor_policy=policy, child_extra_records=(child_commitment,),
                          parent_extra_records=(parent_commitment,))
            after = history["after_child_policy_update"]
            bound = _config(checkout, wasm, history, history)
            configs = {"holder": bound | {"dns_rrsets": child}, "missing": bound,
                       "signed": _config(checkout, wasm, history, after) | {"dns_rrsets": child}}
            endpoints = {}
            for label, config in configs.items():
                _, endpoint = _host(stack, work / label, config)
                outpoint = config["route"]["child"]["lease_outpoint"]
                self.assertEqual(_submit(endpoint, config["route"]["child"]["beef"])["outputsToAdmit"],
                                 [outpoint["vout"]])
                endpoints[label] = endpoint

            traffic, receipts = [], []

            def client(label, chain, origins=(OLD,), *, revoke_during_lookup=False):
                selected = approved_policy(chain)

                def send(origin, request):
                    reply = loopback_lookup(endpoints[label if origin == OLD else "holder"], request)
                    traffic.append({"operation": request["query"]["operation"], "origin": origin,
                                    "request_bytes": reply["requestBytes"], "response_bytes": reply["responseBytes"],
                                    "outputs": len(reply["outputs"])})
                    if revoke_during_lookup and request["query"]["operation"] == "dns_record":
                        selected.revoke()
                    return reply
                return YnsClient(wasm, send=send, allowed_origins=origins, ns_cache=NSCache(),
                                 watermarks=SnapshotWatermarks(work / f"{label}-{len(origins)}.sqlite"),
                                 cache_policy=CachePolicy(30, 5, 30), online_policy=selected)

            def lookup(resolver, chain, name, kind, status, *, operations, label, dns=True):
                traffic.clear()
                request = {"name": name, "kind": kind}
                if dns:
                    request["profile"] = "dns/1"
                answer = resolver.resolve(request, chain_config=chain)
                self.assertEqual(answer["status"], status, answer)
                self.assertEqual((answer["target"], answer["height"]), (chain["view"]["target"], chain["view"]["height"]))
                self.assertEqual([row["operation"] for row in traffic], operations)
                receipts.append({"label": label, "status": status, "height": answer["height"],
                                 "name": name, "kind": kind, "exchanges": list(traffic)})
                return answer

            chain = bound["chain_config"]
            resolver = client("holder", chain)
            addresses = lookup(resolver, chain, NAME, "A", "record", operations=["route", "dns_record"], label="cold")
            self.assertEqual(addresses["rrset"], rrset("api", "A", "c0000239", "c000023a")["rrset"])
            self.assertEqual(addresses["ttl"], 30)
            point = bound["route"]["child"]["lease_outpoint"]
            self.assertEqual(addresses["control_outpoint"], f"{point['txid']}:{point['vout']}")
            lookup(resolver, chain, NAME, "AAAA", "record", operations=["dns_record"], label="known_authority")
            lookup(resolver, chain, NAME, "CNAME", "nodata", operations=["dns_record"], label="existing_name")
            lookup(resolver, chain, "branch.pay.mo", "A", "nodata", operations=["dns_record"], label="empty_nonterminal")
            lookup(resolver, chain, "missing.pay.mo", "A", "nxdomain", operations=["dns_record"], label="absent_in_child")
            alias = lookup(resolver, chain, "alias.pay.mo", "A", "cname", operations=["dns_record"], label="alias_only")
            self.assertEqual(alias["rrset"], child[2]["rrset"])
            lookup(resolver, chain, NAME, "ANY", "unsupported", operations=[], label="unsupported_type")
            plain = lookup(resolver, chain, NAME, "A", "record", operations=["record"], label="legacy", dns=False)
            self.assertEqual(plain["value"], "192.0.2.56")

            missing = lookup(client("missing", chain), chain, NAME, "A", "evidence_unavailable",
                             operations=["route", "dns_record"], label="missing_dns_material")
            self.assertEqual(traffic[-1]["outputs"], 0)
            self.assertNotIn("rrset", missing)
            restored = lookup(client("missing", chain, (OLD, NEW)), chain, NAME, "A", "record",
                              operations=["route", "dns_record", "dns_record"], label="provider_fallback")
            self.assertEqual(restored["rrset"], addresses["rrset"])

            signed_chain = configs["signed"]["chain_config"]
            lookup(client("signed", signed_chain), signed_chain, NAME, "A", "unsupported",
                   operations=["route"], label="signed_policy")
            revoking = client("holder", chain, revoke_during_lookup=True)
            traffic.clear()
            with self.assertRaises(OnlinePolicyError):
                revoking.resolve({"name": NAME, "kind": "A", "profile": "dns/1"}, chain_config=chain)
            self.assertEqual([(row["operation"], row["outputs"]) for row in traffic], [("route", 1), ("dns_record", 1)])
            if report := os.getenv("YNS_DNS_OVERLAY_REPORT"):
                Path(report).write_text(json.dumps({"node": history["node"], "cases": receipts}, indent=2) + "\n",
                                        encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
