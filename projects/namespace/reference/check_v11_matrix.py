"""Pinned Chain-gang v11 replay. Synthetic heights select flags only, never finality."""
from dataclasses import replace
from hashlib import sha256
import argparse
import gzip
import json
from pathlib import Path

from check_sale_transport import SELLER
from check_v11_pair import main as pair_cases
from claim_lineage import parse_history
from claim_v11_fixture import ARCHIVE
from namespace_app import execute
from namespace_project._origin import load_fourthgraph
from namespace_project.path import tx
from offline_path_terminal import sponsor
from offline_registration import advance

engine = load_fourthgraph("fourthgraph.bsv.chain_gang")
diff = load_fourthgraph("fourthgraph.bsv.differential")


def load(group):
    return parse_history(gzip.decompress((ARCHIVE / (group + ".hex.gz")).read_bytes()))


def native(label, raw, parents, expected=True):
    table = {p.txid_wire(): p for p in parents}
    assert set(table) == {i.txid for i in raw.inputs}
    try:
        engine.validate_at_heights(raw, table.values(), spend_height=200, activation_height=2,
                                   utxo_heights=[150]*len(raw.inputs))
    except ValueError as error:
        if expected or not diff.is_chain_gang_script_rejection(error):
            raise
        print("Chain-gang rejected", label, str(error))
    else:
        assert expected, label
        print("Chain-gang accepted", label, raw.txid())


def points(parents):
    return {(p.txid_wire(), n) for p in parents for n in range(len(p.outputs))}


def conflict(view, first, stale):
    branch = view.copy()
    advance(branch, first)
    assert {(i.txid, i.vout) for i in stale.inputs} - branch == {
        (i.txid, i.vout) for i in first.inputs[:2]}
    try:
        advance(branch, stale)
    except ValueError as exc:
        assert str(exc) == "missing or spent fixture input"
    else:
        raise AssertionError("second consumption accepted")
    return branch


def step_rejections():
    """Match the Goldilocks STEP mutations with complete signed-input Script checks."""
    from claim_step import pushes
    from namespace_project.path import script

    parent = load("base")[7]
    moved, = load("transfer")
    funding = load("funding")[12]
    sponsor_point, intent, _ = pushes(moved.inputs[0].script)
    old = parent.outputs[0]
    endpoint = (ARCHIVE / "endpoint.bin").read_bytes()
    assert moved.txid_wire() == endpoint[115:147]

    def check(label, candidate, body=intent, source=parent):
        assert source.outputs[0] == old
        image = tx.preimage_forkid(candidate, 0, old.value, old.script[132:], 0x41)
        witness = b"".join(map(script.push, (sponsor_point, body, image)))
        spend = candidate.with_script(0, witness)
        assert spend.txid() != moved.txid()
        print(label, spend.txid())
        native(label, spend, [source, funding], False)

    def flip(data, i):
        return data[:i] + bytes([data[i]^1]) + data[i+1:]

    lease, *payments = moved.outputs
    changed = replace(lease, script=flip(lease.script, 35))
    check("buyer", replace(moved, outputs=(changed, *payments)), flip(intent, 1))
    copied = replace(parent, locktime=parent.locktime+1)
    first = replace(moved.inputs[0], txid=copied.txid_wire())
    check("copied parent", replace(moved, inputs=(first, moved.inputs[1])), source=copied)
    check("signer", moved, flip(intent, 57))
    check("signature", moved, flip(intent, 90+69))
    payments[0] = replace(payments[0], script=flip(payments[0].script, 6))
    check("payment", replace(moved, outputs=(lease, *payments)))
    print("Copied-parent rejection checks the original signature, not lineage proof.")


def main():
    print("engine", diff.require_chain_gang_pin(Path(__file__).resolve().parents[3] /
                                               "tools/requirements-chronicle.txt"))
    parser = argparse.ArgumentParser()
    parser.add_argument("--step-only", action="store_true")
    args = parser.parse_args()
    step_rejections()
    if args.step_only:
        return
    base, child, funding = map(load, ("base", "child", "funding"))
    moved, = load("transfer")
    claim, = load("claim")
    deposit, = load("deposit")
    root, opened, old = base[0], base[6], base[7]
    assert execute("root", v11=True)["root"] == root.txid()
    parents = {p.txid_wire(): p for p in [root, deposit, *funding]}
    live = points(parents.values())
    def apply(name, raw):
        native(name, raw, [parents[i.txid] for i in raw.inputs])
        advance(live, raw)
        parents[raw.txid_wire()] = raw

    for i, raw in enumerate(base[1:7], 1):
        apply("EXPAND " + "money"[:i] if i < 6 else "OPEN", raw)
    def check_pair(label, raw, pair, expected):
        price = 6799 if label == "low" else 6800
        is_bid = len(raw.outputs) > 1
        funds = sponsor(pair[0], price if is_bid else 0)
        native(label, raw, [*pair, funds], expected)

    raised, current = pair_cases(native=check_pair)
    native("SETTLE after BID", current, [raised, sponsor(raised, 0)])
    live.update(points([sponsor(opened, 6800), sponsor(raised, 0)]))
    raised_branch = conflict(live, raised, old)
    advance(raised_branch, current)
    conflict(live, old, raised)
    print("fixture view rejected both stale spends; no node, clock or miner policy checked")

    apply("SETTLE without BID", old)
    for i, raw in enumerate(child, 1):
        apply("moneygod branch " + str(i), raw)
    apply("TRANSFER", moved)
    assert claim.inputs[0].txid == moved.txid_wire() and claim.outputs[0] == moved.outputs[0]
    apply("two-share CLAIM local locks only", claim)
    history = b"".join(t.serialize().hex().encode()+b"\n" for t in base)
    for op in ("renew", "zone"):
        kwargs = {"zone":"55"*32} if op=="zone" else {}
        result = execute(op, v11=True, history=history, name="money.", public_key=SELLER, **kwargs)
        unsigned = tx.Transaction.parse(bytes.fromhex(result["unsigned_tx"]))
        assert unsigned.inputs[0].txid == old.txid_wire() and not any(i.script for i in unsigned.inputs)
        lock = unsigned.outputs[0].script
        assert int.from_bytes(lock[87:91],"little") == (105000 if op=="renew" else 52500)
        assert lock[55:87] == (bytes.fromhex("55"*32) if op=="zone" else old.outputs[0].script[55:87])
        print(op, "unsigned only")
    for op in ("list", "buyout", "cancel"):
        result = execute(op, v11=True)
        assert result["reason"]=="unsupported_v11_market_path" and "unsigned_tx" not in result
        print(op, result["reason"])
    sources = [child[3],deposit]
    selected = [i.txid[::-1].hex()+":"+str(i.vout) for i in claim.inputs[1:3]]
    # The second deposit is synthetic so use the application's explicit
    # two-source v11 action. It cannot be invented by replaying Path.
    endpoint = (ARCHIVE/"endpoint.bin").read_bytes()
    assert endpoint[115:151] == claim.inputs[0].outpoint()
    assert endpoint[151:183] == sha256(claim.outputs[0].serialize()).digest()
    copied = replace(moved, locktime=moved.locktime+1)
    assert copied.outputs[0] == moved.outputs[0] and copied.txid_wire() != endpoint[115:147]
    for lease in (moved, copied):
        result = execute("claim", name="money.", sources=sources, lease=lease, selected=selected)
        assert result["reason"] == "native_verifier_unavailable" and "unsigned_tx" not in result
    print("app withheld both templates; no proof-based Script rejection of copied NFT")
    print(json.dumps(dict(root=root.txid(), selected=selected, proof=result["reason"],
                          node="not_run", currentness="unknown")))


if __name__ == "__main__":
    main()
