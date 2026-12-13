"""Compare native and packaged Zone WASI DNS/1 results and proofs."""

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "fourthgraph/namespace"), str(ROOT / "fourthgraph/lineage_snark")]

from build_zone_state import build
from wasm_session import WasmSession


def record(relative, kind, value):
    return {"key": {"relative": relative, "kind": kind}, "value": value}


def rrset(relative, kind, *rdata):
    return {"relative": relative, "rrset": {"kind": kind, "ttl": 60, "rdata": list(rdata)}}


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


@unittest.skipUnless(os.environ.get("YNS_TEST_DNS_ZONE_WASM") == "1", "enable the native and WASI build")
class DnsZoneWasmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory(prefix="yns-zone-dns-wasm-")
        cls.addClassCleanup(directory.cleanup)
        package = build(Path(directory.name) / "package")
        target = ROOT / "target"
        subprocess.run(["cargo", "build", "--locked", "--target-dir", str(target)], cwd=ROOT, check=True)
        cls.native = target / "debug" / "namespace-reference"
        cls.session = cls.enterClassContext(WasmSession(package["file"], package["sha256"]))

    def call(self, command, *, rejected=False, **fields):
        packet = json_bytes({"command": command, **fields})
        native = subprocess.run([str(self.native)], input=packet, capture_output=True, timeout=30)
        recv = json.loads(self.session.call("state", command, packet))
        if rejected:
            self.assertNotEqual(native.returncode, 0)
            self.assertEqual(recv["status"], "error")
            self.assertEqual(recv["code"], "rejected")
            self.assertIn(recv["detail"].encode(), native.stderr)
            return None
        self.assertEqual(native.returncode, 0, native.stderr)
        self.assertEqual(recv["status"], "ok", recv)
        self.assertEqual(native.stdout.rstrip(b"\n"), json_bytes(recv["value"]))
        return recv["value"]

    def prepare(self, rrsets, others=(), *, committed=True):
        records = list(others)
        if committed:
            records.append(self.call("dns_zone_commitment", rrsets=rrsets))
        head = {"chain": "01" * 32, "target": "02" * 32, "height": 50,
                "root": {"txid": "03" * 32, "vout": 0}, "outpoint": {"txid": "04" * 32, "vout": 0},
                "round_id": "05" * 32, "rules": "06" * 32, "expiry_height": 60,
                "zone_root": self.call("zone_root", records=records)["zone"]}
        return records, head

    def prepare_lookup(self, zone, rrsets, relative, kind):
        records, authority = zone
        proof = self.call("prove_dns_zone", records=records, rrsets=rrsets, relative=relative, kind=kind)
        return {"authority": authority, "relative": relative, "kind": kind, "proof": proof}

    def test_complete_rrsets_and_exact_absence_under_one_authority(self):
        # api.pay.mo plus a deep non-delegated local record. CNAME is a single
        # proved hop to api.pay.mo; network routing remains a caller operation.
        rrsets = [rrset("api", "A", "c000023a", "c0000239"), rrset("host", "AAAA", "20010db8" + "00" * 11 + "23"),
                  rrset("alias", "CNAME", "0361706903706179026d6f00"), rrset("leaf.branch", "A", "c0000239")]
        expected = "1:9d926f28561fdf47a2c17cfc3e564ff7a65428dba2fbdf0b7b09a525cb4ce516"
        for addresses in [rrsets[0], rrset("api", "A", "c0000239", "c000023a")]:
            self.assertEqual(self.call("dns_zone_commitment", rrsets=[addresses])["value"], expected)

        zone = self.prepare(rrsets)
        for relative, kind, status in [
            ("api", "A", "record"), ("host", "AAAA", "record"), ("api", "AAAA", "nodata"),
            ("@", "A", "nodata"), ("missing", "A", "nxdomain"), ("no.branch", "A", "nxdomain"),
            ("branch", "A", "nodata"), ("leaf.branch", "A", "record"), ("alias", "CNAME", "record"),
            ("alias", "A", "cname"),
        ]:
            with self.subTest(relative=relative, kind=kind):
                request = self.prepare_lookup(zone, rrsets, relative, kind)
                answer = self.call("verify_dns_zone", **request)
                self.assertEqual(answer["status"], status)
                if (relative, kind) == ("api", "A"):
                    self.assertEqual(answer["rrset"], rrset("api", "A", "c0000239", "c000023a")["rrset"])

        empty = self.prepare_lookup(self.prepare([]), [], "@", "A")
        self.assertEqual(self.call("verify_dns_zone", **empty), {"status": "nodata"})

    def test_proof_omissions_bad_material_and_zone_policy(self):
        sets = [rrset("api", "A", "c0000239", "c000023a"), rrset("leaf.branch", "A", "c0000239")]
        zone = self.prepare(sets)
        answer = self.prepare_lookup(zone, sets, "api", "A")
        for change in [
            {"rdata": ["c0000239"]}, {"rdata": ["c0000239", "c0000239"]},
            {"rdata": ["c000023a", "c0000239"]}, {"rdata": ["c0000239", "c000023a", "c000023b"]}, {"ttl": 61},
        ]:
            edited = deepcopy(answer)
            edited["proof"]["tree"]["terminal"]["rrset"].update(change)
            self.call("verify_dns_zone", rejected=True, **edited)

        for missing in ["cut", "offline", "commitment", "tree"]:
            edited = deepcopy(answer)
            edited["proof"][missing] = None
            self.assertEqual(self.call("verify_dns_zone", **edited), {"status": "evidence_unavailable"})
        edited = deepcopy(answer)
        edited["authority"]["zone_root"] = "09" * 32
        self.call("verify_dns_zone", rejected=True, **edited)
        edited = deepcopy(answer)
        edited["authority"]["height"] = edited["authority"]["expiry_height"]
        self.assertEqual(self.call("verify_dns_zone", **edited), {"status": "expired"})
        self.call("prove_dns_zone", rejected=True, records=zone[0], rrsets=sets[:1], relative="api", kind="A")

        presence = self.prepare_lookup(zone, sets, "branch", "A")
        edited = deepcopy(presence)
        edited["proof"]["tree"]["terminal"] = None
        self.assertEqual(self.call("verify_dns_zone", **edited), {"status": "evidence_unavailable"})
        edited = deepcopy(presence)
        edited["proof"]["tree"]["terminal"]["relative"] = "wrong"
        self.call("verify_dns_zone", rejected=True, **edited)

        for other in [(), (record("@", "YNSDNS", "2:" + "01" * 32),), (record("@", "YNSOFFLINE", "policy"),)]:
            scoped = self.prepare(sets, other, committed=bool(other) and other[0]["key"]["kind"] == "YNSOFFLINE")
            unsupported = self.prepare_lookup(scoped, sets, "api", "A")
            self.assertEqual(self.call("verify_dns_zone", **unsupported), {"status": "unsupported"})

    def test_parent_dns_does_not_override_the_actual_delegation(self):
        rrsets = [rrset("api.pay", "A", "c0000239")]
        cut = {"parent_round_id": "05" * 32, "child_root": {"txid": "07" * 32, "vout": 0},
               "child_round_id": "08" * 32, "child_rules": "09" * 32}
        scoped = self.prepare(rrsets, [record("pay", "YNSDELEGATION", json_bytes(cut).decode())])
        for relative in ["api.pay", "missing.pay"]:
            query = self.prepare_lookup(scoped, rrsets, relative, "A")
            self.assertEqual(self.call("verify_dns_zone", **query), {"status": "delegated", "cut": cut})
        parent_only = self.prepare_lookup(self.prepare(rrsets), rrsets, "api.pay", "A")
        parent_only["authority"] = scoped[1]
        self.call("verify_dns_zone", rejected=True, **parent_only)


if __name__ == "__main__":
    unittest.main()
