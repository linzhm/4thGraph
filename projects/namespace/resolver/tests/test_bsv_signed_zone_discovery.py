"""YNSINDEX authority and BRC-24 discovery hints stay separate."""

from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from threading import Barrier
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fourthgraph" / "namespace"))

import bsv_signed_zone_discovery as discovery
from bsv_offchain_authority import Authority


OFFICIAL = "https://ns-a.yns.test"
REPLICA = "https://index.yns.test"
UNKNOWN = "https://not-configured.yns.test"


def authority():
    point = lambda ch: (ch * 64, 0)
    return Authority("pay.mo", "a" * 64, point("1"), point("2"), "b" * 64, "c" * 64, point("3"), point("4"),
                     "d" * 64, "e" * 40, "f" * 64, 115, 160, None)


def output(origin):
    return {"beef": [0], "outputIndex": 0, "context": list(json.dumps({"origin": origin}).encode())}


class DiscoveryTests(unittest.TestCase):
    def test_official_routes_first_and_overlay_is_lazily_consulted(self):
        head = authority()
        cache = discovery.NSCache()
        with patch.object(discovery, "_wasm", return_value={"value": discovery.format_ynsindex([OFFICIAL, UNKNOWN])}):
            self.assertEqual(cache.verify_and_store(None, head, {"opening": 1}), (OFFICIAL, UNKNOWN))
        questions = []

        def lookup(question):
            questions.append(question)
            return {"type": "output-list", "outputs": [output(UNKNOWN), output(REPLICA), output(OFFICIAL)]}

        queue = discovery.provider_candidates(head, [REPLICA, OFFICIAL], cache=cache, overlay_lookup=lookup)
        self.assertEqual(next(queue), discovery.Provider(OFFICIAL, "official", "ynsindex"))
        self.assertEqual(questions, [])
        self.assertEqual(list(queue), [discovery.Provider(REPLICA, "replica", "overlay")])
        self.assertEqual(questions, [discovery.overlay_query(head)])

    def test_cache_distinguishes_same_height_fork_outpoint_zone_and_expiration(self):
        fake_clock = [0]
        cache = discovery.NSCache(ttl=4, clock=lambda: fake_clock[0])
        head = authority()
        with patch.object(discovery, "_wasm", return_value={"value": None}):
            self.assertEqual(cache.verify_and_store(None, head, {"opening": "absent"}), ())
        self.assertEqual(cache.get(head), ())
        for changed in (replace(head, target="0" * 64), replace(head, height=116),
                        replace(head, _outpoint=("7" * 64, 0)), replace(head, _parent_outpoint=("8" * 64, 0)),
                        replace(head, zone_root="9" * 64), replace(head, effective_expiry_height=159)):
            with self.subTest(changed=changed):
                self.assertIsNone(cache.get(changed))
        with self.assertRaisesRegex(ValueError, "independently selected"):
            cache.get(replace(head, height=head.effective_expiry_height))
        fake_clock[0] = 4
        self.assertIsNone(cache.get(head))

    def test_overlay_hints_cannot_cache_claimed_ns_or_trigger_unconfigured_routes(self):
        head, cache = authority(), discovery.NSCache()
        visited = []

        def fetch(origin, selected):
            self.assertEqual(selected, head)
            visited.append(origin)
            return {"pretend": "official"}

        def lookup(question):
            self.assertEqual(question["query"]["target"], head.target)
            return {"type": "output-list", "outputs": [output(UNKNOWN), output(REPLICA), output(REPLICA)]}

        with patch.object(discovery, "_wasm", side_effect=ValueError("invalid opening")) as wasm:
            result = discovery.discover_ns(None, head, cache=cache, allowed_origins=[REPLICA],
                                           fetch_index=fetch, overlay_lookup=lookup)
        self.assertIsNone(result.nameservers)
        self.assertIsNone(cache.get(head))
        self.assertEqual(visited, [REPLICA])
        wasm.assert_called_once_with(None, "verify_zone_record", root=head.zone_root, key=discovery.INDEX_KEY,
                                     proof={"pretend": "official"})

    def test_noncanonical_ynsindex(self):
        for invalid in ("https://127.0.0.1", "https://localhost", "https://ns-a.yns.test:443", "https://ns-a.yns.test/",
                        "https://ns-a.yns.test@other.yns.test", "https://ns-a.yns.test?", "https://NS-A.yns.test"):
            with self.subTest(origin=invalid), self.assertRaises(ValueError):
                discovery.format_ynsindex([invalid])

    def test_invalidation_while_wasm_is_verifying_cannot_refill_old_entry(self):
        head, cache = authority(), discovery.NSCache()
        entered, resume = Barrier(2, timeout=5), Barrier(2, timeout=5)
        def verify(*_args, **_kwargs):
            entered.wait(); resume.wait()
            return {'value': discovery.format_ynsindex([OFFICIAL])}
        with patch.object(discovery, '_wasm', side_effect=verify):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(cache.verify_and_store, None, head, {'opening': 1})
                entered.wait(); cache.invalidate_outpoint(head.control_outpoint); resume.wait()
                self.assertEqual(future.result(timeout=5), (OFFICIAL,))
        self.assertIsNone(cache.get(head))

    def test_clock_reentrant_invalidation_fails_even_if_callback_swallows(self):
        head = authority()
        state = {'reenter': False}
        def clock():
            if state['reenter']:
                try: cache.invalidate_outpoint(head.control_outpoint)
                except RuntimeError: pass
            return 0
        cache = discovery.NSCache(clock=clock)
        with patch.object(discovery, '_wasm', return_value={'value': None}):
            cache.verify_and_store(None, head, {'opening': 1})
        state['reenter'] = True
        with self.assertRaisesRegex(RuntimeError, 're-enter'):
            cache.get(head)

    def test_invalidation_during_slow_cache_clock_cannot_return_old_index(self):
        head, state = authority(), {'wait': False}
        entered, resume = Barrier(2, timeout=5), Barrier(2, timeout=5)
        def clock():
            if state['wait']:
                entered.wait(); resume.wait()
            return 0
        cache = discovery.NSCache(clock=clock)
        with patch.object(discovery, '_wasm', return_value={'value': None}):
            cache.verify_and_store(None, head, {'opening': 1})
        state['wait'] = True
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(cache.get, head)
            entered.wait()
            cache.invalidate_outpoint(head.control_outpoint)
            resume.wait()
            self.assertIsNone(future.result(timeout=5))


MANIFEST = os.environ.get("YNS_DISCOVERY_WASM_MANIFEST")


@unittest.skipUnless(MANIFEST, "set YNS_DISCOVERY_WASM_MANIFEST to the local state WASM manifest")
class WasmDiscoveryTests(unittest.TestCase):
    def test_real_zone_opening_accepts_replica_transport_and_rejects_tampering(self):
        manifest = Path(MANIFEST)
        config = SimpleNamespace(manifest=manifest, manifest_sha256=sha256(manifest.read_bytes()).hexdigest())
        records = [{"key": discovery.INDEX_KEY, "value": discovery.format_ynsindex([OFFICIAL])}]
        root = discovery._wasm(config, "zone_root", records=records)["zone"]
        proof = discovery._wasm(config, "prove_zone_record", records=records, key=discovery.INDEX_KEY)
        head = replace(authority(), zone_root=root)

        def fetch(origin, selected):
            self.assertEqual(selected, head)
            if origin == OFFICIAL:
                return proof | {"value": discovery.format_ynsindex([UNKNOWN])}
            self.assertEqual(origin, REPLICA)
            return proof

        cache = discovery.NSCache()
        result = discovery.discover_ns(config, head, cache=cache, allowed_origins=[OFFICIAL, REPLICA], fetch_index=fetch)
        self.assertEqual(result.nameservers, (OFFICIAL,))
        self.assertEqual(result.source, REPLICA)
        self.assertEqual([origin for origin, _ in result.errors], [OFFICIAL])
        self.assertEqual(cache.get(head), (OFFICIAL,))


if __name__ == "__main__":
    unittest.main()
