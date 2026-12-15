"""Offline positive cache for the pinned Hosted query. No chain or DNS access."""
import json
import statistics
import time
from replay_zone_recovery import LEASED, leased_fixture, resolver


class Cache:
    def __init__(self):
        self.leases = {}
        self.records = {}

    def query(self, selected, name, kind, read):
        # selected is an independent local fixture input, never returned by read.
        if name != LEASED or kind != "A":
            return "unknown_name", None
        if not selected:
            return "evidence_unavailable", None
        parent, child = selected
        point = child["outpoint"]
        # Scope each outpoint to the full selected parent/child context, including
        # target, heights, expiries, delegation, rounds and rules. No mutable aliases.
        lease = (point["txid"], point["vout"], json.dumps(selected, sort_keys=True))
        root = self.leases.get(lease)
        if root is not None and all(h["height"] < h["expiry_height"] for h in selected):
            key = (root, name, kind)
            if key in self.records:
                return "record", self.records[key]

        try:
            proof = json.loads(read(name, child["zone_root"]))
            result = resolver(dict(command="verify_leased_zone", parent=parent, child=child,
                                   name=name, kind=kind, proof=proof))
        except (ValueError, LookupError):
            return "evidence_unavailable", None
        if result["status"] != "record":
            return result["status"], None
        if result["authority"] != child:
            return "evidence_unavailable", None
        root = child["zone_root"]
        self.records[root, name, kind] = result["value"]
        self.leases[lease] = root
        return "record", result["value"]


def measure():
    heads, earlier, original = leased_fixture()
    old, new = heads
    packets = [json.dumps(earlier).encode(), original]
    archive = {(LEASED, pair[1]["zone_root"]): raw for pair, raw in zip(heads, packets)}
    samples = {}

    for _ in range(11):
        cache = Cache()

        def run(label, view, expected):
            reads = []

            def read(name, root):
                packet = archive[name, root]
                reads.append(len(packet))
                return packet

            start = time.perf_counter_ns()
            answer = cache.query(view, LEASED, "A", read)
            elapsed = time.perf_counter_ns() - start
            assert answer == ("record", expected)
            assert len(reads) == int(label in ("cold", "refresh"))
            samples.setdefault(label, []).append((len(reads), sum(reads), elapsed))

        run("cold", old, "192.0.2.10")
        run("hot", old, "192.0.2.10")
        run("refresh", new, "192.0.2.56")
        run("hot_after_refresh", new, "192.0.2.56")

    for label, rows in samples.items():
        calls, size, ns = zip(*rows)
        assert len(set(zip(calls, size))) == 1
        print(label, dict(n=len(rows), reads_per_query=calls[0], proof_bytes=size[0],
                          median_us=statistics.median(ns) / 1000))

    cache = Cache()
    def query(view, packet, name=LEASED):
        return cache.query(view, name, "A", lambda *_: packet)

    assert query(old, packets[0]) == ("record", "192.0.2.10")
    assert query(new, packets[0]) == ("evidence_unavailable", None)
    assert len(cache.leases) == len(cache.records) == 1
    assert query(new, original) == ("record", "192.0.2.56")
    expired = [dict(h, height=150) for h in new]
    assert query(expired, original) == ("expired", None)
    assert query(new, original, "unknown.pay.mo") == ("unknown_name", None)
    assert query(None, original) == ("evidence_unavailable", None)
    assert len(cache.leases) == len(cache.records) == 2
    print("PASS stale, expiry, unknown name, missing view, no negative cache. Static only.")


if __name__ == "__main__":
    measure()
