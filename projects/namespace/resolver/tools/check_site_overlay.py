"""Offline local namespace-app response contract, no Testnet fallback."""
import hashlib
import json
import subprocess
from check_snapshot_overlay_cli import base, run


def resolve(packet, view, name="api.pay.mo"):
    return json.loads(run("snapshot_lookup", "site", name, "--overlay-stdin",
                          "--snapshot", view, packet=packet))


def main():
    a, b, c, d = run("zone_answer", "--pair").splitlines()
    assert a == b and c == d
    for packet, height, address in [(b, 99, "192.0.2.10"), (d, 100, "192.0.2.56")]:
        view = f"leased-{height}"
        item = resolve(packet, view)
        assert item["resolution"] == "verified" and item["height"] == height
        assert not item["chain_verified"] and item["value"] == address
        evidence = item["address_evidence"]
        raw = evidence["request_utf8"].encode()
        assert hashlib.sha256(raw).hexdigest() == evidence["sha256"]
        heads = "heads-99.json" if height == 99 else "heads.json"
        pinned = json.loads((base / "scripts/namespace-app" / heads).read_bytes())
        req = json.loads(raw)
        assert [req["parent"], req["child"]] == pinned
        assert req["name"] == "api.pay.mo" and req["kind"] == "A"
        result = json.loads(subprocess.check_output(
            ["cargo", "run", "--offline", "--locked", "--quiet", "--bin", "namespace-reference"],
            cwd=base, input=raw))
        assert result["authority"] == pinned[1] and result["value"] == address
        print(view, address, len(raw), "bytes independently verified")
    answer = json.loads(d)
    answer["result"]["value"] = "192.0.2.99"
    assert resolve(json.dumps(answer).encode(), view) == item
    answer["result"]["proof"]["record"]["value"] = "192.0.2.99"
    for row in (resolve(json.dumps(answer).encode(), view), resolve(b, view),
                resolve(b"", view), resolve(d, "testnet"), resolve(d, view, "other.pay.mo")):
        assert row["resolution"] == "unavailable" and "value" not in row and "address_evidence" not in row
    print("hint ignored; changed proof, stale root, missing, testnet and wrong name unavailable")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    main()
