"""Export once from the public batch case. Default verification uses only saved bytes."""
import argparse
from dataclasses import replace
import gzip
import json
from hashlib import sha256
from pathlib import Path

from claim_abi import lineage_bytes, measure
from claim_lineage import BASE, issuance, parse_history, rules, statement, verify_lineage
from check_claim_continuation import continue_transfer, point
from namespace_project.path import tx
from offline_five import verify_input
from offline_path_cli import funding
from offline_path_terminal import sponsor

FIX = Path(__file__).parent / "fixtures"
ARCHIVE = FIX / "claim-v11"
GROUPS = {"base": 8, "child": 5, "transfer": 1, "claim": 1, "deposit": 1, "funding": 14}


def sources(rows):
    # One sponsor per non-root history row, then the CLAIM sponsor.
    return [funding(rows[n], 0 if not n else len(rows[n].outputs)-1) for n in range(5)] + [
        sponsor(rows[5], 6400), sponsor(rows[6], 0),
        *[funding(rows[n], len(rows[n].outputs)-1) for n in (5, 8, 9)],
        sponsor(rows[10], 6400), sponsor(rows[11], 0), sponsor(rows[7], 2000), sponsor(rows[13], 0)]


def materials(groups):
    if {k:len(v) for k,v in groups.items()} != GROUPS:
        raise ValueError("incomplete witness")
    rows = groups["base"] + groups["child"] + groups["transfer"]
    claim, = groups["claim"]
    second, = groups["deposit"]
    policies, path = rules(batch=True)
    policy = policies["money"]
    pins = json.loads((FIX / "claim-abi.json").read_text())["v11"]
    public = verify_lineage(claim, rows, policies, path, batch=True)
    if measure(rows, claim, policy, public) != pins:
        raise ValueError("different v11 vector")
    if groups["funding"] != sources(rows):
        raise ValueError("changed sponsor")
    seen = set()
    for transaction, funds in zip(rows[1:]+[claim], groups["funding"], strict=True):
        if transaction.inputs[-1].outpoint() != point(funds):
            raise ValueError("wrong funding outpoint")
        for item in transaction.inputs:
            if item.outpoint() in seen:
                raise ValueError("repeated input")
            seen.add(item.outpoint())
    if (point(second) != claim.inputs[2].outpoint() or second.outputs != (rows[11].outputs[7],)):
        raise ValueError("different synthetic deposit")
    for i, output in enumerate((rows[-1].outputs[0], rows[11].outputs[7], second.outputs[0])):
        code = policy.lease_code if i == 0 else output.script
        verify_input(claim, output, code, claim.inputs[i].script, i)

    settled = rows[7]
    issued = issuance(groups["base"], policies, path)
    base = lineage_bytes(issued)
    final = continue_transfer(base, settled, rows[-1], claim, policy, point(rows[0]))
    if final != lineage_bytes(public) or final.hex() != pins["public_hex"]:
        raise ValueError("continuation differs from pinned ABI")
    old = json.loads(gzip.decompress((FIX / "claim-v8-edges.json.gz").read_bytes()))
    images = {}
    for key in ("journal487", "journal488"):
        j = bytes.fromhex(old[key])
        images[key] = j[8:40].hex()
        try:
            continue_transfer(j, settled, rows[-1], claim, policy, point(rows[0]))
        except ValueError as exc:
            if str(exc) != "wrong checkpoint version":
                raise
        else:
            raise ValueError("legacy journal accepted")
    if images["journal487"] == images["journal488"]:
        raise ValueError("legacy guest identity conflated")
    files = {"settle.bin":base, "endpoint.bin":final, "settle.json":statement(issued)+b"\n",
             "endpoint.json":statement(public)+b"\n"}
    manifest = dict(graph="isolated-two-share-v11", abi="YNSLIN01", source="2b0611b51a34af4e92397d1889c555f2a714a3ea",
                    base_proof="missing", approved_guest_image=None, excluded_images=images,
                    profiles={p:sha256((BASE/p).read_bytes()).hexdigest() for p in
                              ("cases.named-five-v10.json","cases.raises-five-v9.json")},
                    shares=["moneygod. OPEN:7","synthetic deposit:0"], txids={})
    for name, transactions in groups.items():
        files[name+".hex.gz"] = b"".join(t.serialize().hex().encode()+b"\n" for t in transactions)
        manifest["txids"][name] = [t.txid() for t in transactions]
    manifest["uncompressed_sha256"] = {k:sha256(v).hexdigest() for k,v in files.items()}
    files["manifest.json"] = (json.dumps(manifest, sort_keys=True, indent=2)+"\n").encode()
    return files


def export(directory):
    from check_batch_claim import check
    rows, claim, second = check(export_inputs=True)
    files = materials(dict(base=rows[:8], child=rows[8:13], transfer=rows[13:], claim=[claim],
                           deposit=[second], funding=sources(rows)))
    directory.mkdir()
    for k,v in files.items():
        (directory/k).write_bytes(gzip.compress(v, mtime=0) if k.endswith(".gz") else v)


def read(directory):
    groups = {}
    encoded = {}
    for name in GROUPS:
        key = name+".hex.gz"
        with gzip.open(directory/key) as stream:
            encoded[key] = stream.read(8388609)
        groups[name] = parse_history(encoded[key])
    files = materials(groups)
    for k,v in files.items():
        if (encoded[k] if k in encoded else (directory/k).read_bytes()) != v:
            raise ValueError("archive mismatch: "+k)
    return groups, files["settle.bin"], files["endpoint.bin"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="new directory for deterministic offline synthesis")
    args = parser.parse_args()
    if args.export:
        export(args.export)
    groups, base, final = read(args.export or ARCHIVE)
    for change, reason in (({"transfer":[]}, "incomplete witness"),
                           ({"deposit":[replace(groups["deposit"][0], locktime=1)]}, "different synthetic deposit")):
        try:
            materials(groups | change)
        except ValueError as exc:
            if str(exc) != reason:
                raise
            print("rejected", reason)
        else:
            raise AssertionError(reason)
    print("SETTLE", sha256(base).hexdigest(), "BASE proof missing")
    print("endpoint", sha256(final).hexdigest(), "CLAIM", groups["claim"][0].txid())
