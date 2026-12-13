"""Replay the pre-zk comparison transactions with resolved input data."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path

from contract import NETWORK, RULE_VERSION, SUPPLY, Token, artifact_digest, script_code
from payment import ordinary_output, prepare, sign_payment
from fourthgraph.benchmark.cases import seed
from fourthgraph.benchmark.validation import Node, chain_verdict, timed
from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Input, Outpoint, Transaction
from fourthgraph.replay.workflow import TestKeys


FEE = 1_000
RULES = Path(__file__).with_name("rules.json")


def dump(path, document):
    path.write_text(json.dumps(document, sort_keys=True, indent=2) + "\n")


def build_fixture(output, *, samples=5):
    output.mkdir(parents=True, exist_ok=True)
    keys = TestKeys()
    transactions = {}
    cases = {}
    if chain_metadata()['commit'] != CONTEXT_PIN:
        raise ValueError('unexpected chain-gang engine pin')
    cookie = os.environ.get("REGTEST_COOKIE")
    node = Node(os.environ.get("REGTEST_URL", "http://127.0.0.1:18443"), cookie) if cookie else None

    def funding(label, role):
        tx = Transaction((Input(seed("colorroot/funding/" + label), 0),),
                         (ordinary_output(50_000, keys.public[role]),))
        transactions[tx.txid()] = tx
        return UTXO(tx, 0)

    issuer = funding("issuer", "operator")
    rules = dict(network=NETWORK, version=RULE_VERSION, supply=SUPPLY,
                 issuer=keys.public["operator"].hex(), artifact_sha256=artifact_digest(),
                 anchor=issuer.outpoint.text())
    if json.loads(RULES.read_text()) != rules:
        raise ValueError("local rules do not match the compiled experiment")

    def signed(previous, owners, destinations, *, anchor=issuer.outpoint, **controls):
        outputs = tuple(Token(anchor, units, keys.public[owner]).output() for units, owner in destinations)
        tx = prepare(previous, outputs, keys.public["settle"], FEE)
        return sign_payment(tx, previous, tuple((role, keys.public[role]) for role in owners),
                            keys.sign, **controls)

    def record(name, tx, *, script_check=None, expected=True):
        parents = tuple(transactions[i.txid[::-1].hex()] for i in tx.inputs)
        validity, elapsed = timed(lambda: chain_verdict(tx, parents), samples if expected else 0)
        if validity != expected:
            raise AssertionError((name, validity))
        node_result = node.verdicts(tx, parents, timeout_us=100_000) if node else None
        if node_result is not None and all(node_result) != expected:
            raise AssertionError((name, node_result))
        fee = sum(p.outputs[i.vout].value for p, i in zip(parents, tx.inputs, strict=True))
        fee -= sum(o.value for o in tx.outputs)
        cases[name] = {
            "txid": tx.txid(), "bytes": len(tx.serialize()), "vin": [
                Outpoint(i.txid, i.vout).text() for i in tx.inputs],
            "vout": [Outpoint(tx.txid_wire(), i).text() for i in range(len(tx.outputs))],
            "unlock_bytes": [len(i.script) for i in tx.inputs],
            "prev_lock_bytes": [len(p.outputs[i.vout].script) for p, i in zip(parents, tx.inputs, strict=True)],
            "output_lock_bytes": [len(o.script) for o in tx.outputs],
            "output_sats": [o.value for o in tx.outputs], "fee_sats": fee,
            "chain_gang": validity, "chain_gang_median_ms": elapsed, "script_control": script_check,
            "bsv_node_verifyscript": node_result,
        }
        transactions[tx.txid()] = tx

    def pay(name, inputs, owners, destinations):
        fees = funding(name, "settle")
        tx = signed((*inputs, fees), (*owners, "settle"), destinations)
        record(name, tx)
        return tx

    mint = signed((issuer,), ("operator",), ((SUPPLY, "alice"),))
    record("issuance", mint)
    full = pay("full", (UTXO(mint, 0),), ("alice",), ((SUPPLY, "bob"),))
    full_coin = UTXO(full, 0)
    onward = pay("respend", (full_coin,), ("bob",), ((SUPPLY, "alice"),))
    split = pay("split", (UTXO(onward, 0),), ("alice",), ((4_000, "alice"), (6_000, "bob")))
    left = pay("left-parent", (UTXO(split, 0),), ("alice",), ((4_000, "review"),))
    right = pay("right-parent", (UTXO(split, 1),), ("bob",), ((6_000, "bob"),))
    merged = pay("merge", (UTXO(left, 0), UTXO(right, 0)), ("review", "bob"), ((SUPPLY, "alice"),))
    depth = merged
    for hop in range(1, 5):
        owner, next_owner = ("alice", "bob") if hop % 2 else ("bob", "alice")
        depth = pay(f"depth-{hop}", (UTXO(depth, 0),), (owner,), ((SUPPLY, next_owner),))

    foreign = funding("foreign-issuer", "operator")
    foreign_mint = signed((foreign,), ("operator",), ((SUPPLY, "bob"),), anchor=foreign.outpoint)
    transactions[foreign_mint.txid()] = foreign_mint
    foreign_split = signed((UTXO(foreign_mint, 0), funding("foreign-split", "settle")),
                           ("bob", "settle"), ((6_000, "bob"), (4_000, "alice")), anchor=foreign.outpoint)
    transactions[foreign_split.txid()] = foreign_split
    foreign_right = signed((UTXO(foreign_split, 0), funding("foreign-right", "settle")),
                           ("bob", "settle"), ((6_000, "bob"),), anchor=foreign.outpoint)
    transactions[foreign_right.txid()] = foreign_right
    assert Token.read(UTXO(foreign_right, 0).output) == replace(Token.read(UTXO(right, 0).output),
                                                              anchor=foreign.outpoint)
    other = signed((UTXO(left, 0), UTXO(foreign_right, 0), funding("foreign-merge", "settle")),
                   ("review", "bob", "settle"), ((SUPPLY, "alice"),))
    record("foreign-anchor", other, expected=False, script_check="partner anchor and successor asset")

    source = UTXO(left, 0)
    unauthorized = signed((source, funding("wrong-holder", "settle")),
                          ("bob", "settle"), ((4_000, "alice"),))
    record("wrong-holder", unauthorized, script_check="vin 0 holder CHECKSIGVERIFY", expected=False)
    unauthorized_issue = signed((issuer,), ("bob",), ((SUPPLY, "alice"),))
    record("wrong-issuer", unauthorized_issue, script_check="vin 0 issuer P2PKH", expected=False)
    inflation = signed((source, funding("inflation", "settle")),
                       ("review", "settle"), ((4_001, "alice"),))
    record("inflation", inflation, script_check="vin 0 conserves exact token units", expected=False)
    previous = (source, funding("extra-output", "settle"))
    destination = Token(issuer.outpoint, 4_000, keys.public["alice"]).output()
    unsigned = prepare(previous, (destination,), keys.public["settle"], FEE)
    extra = Token(issuer.outpoint, 1, keys.public["bob"]).output()
    actual = replace(unsigned, outputs=(destination, extra,
                     replace(unsigned.outputs[-1], value=unsigned.outputs[-1].value - extra.value)))
    tampered = sign_payment(actual, previous, (("review", keys.public["review"]), ("settle", keys.public["settle"])),
                            keys.sign, binding_outputs=unsigned.outputs)
    record("extra-output", tampered, script_check="vin 0 binds complete ordered outputs", expected=False)
    replaced = signed((UTXO(left, 0), UTXO(right, 0), funding("partner-substitution", "settle")),
                      ("review", "bob", "settle"), ((SUPPLY, "alice"),),
                      partner_override={0: foreign_right.serialize()})
    record("partner-substitution", replaced, script_check="vin 0 authenticates other parent txid", expected=False)

    dump(output / "colorroot.json", {
        "engine": chain_metadata(), "bsv_node": node.version if node else None,
        "cases": cases,
        "transactions": {txid: tx.serialize().hex() for txid, tx in transactions.items()},
    })
    (output / "transfer.hex").write_text(script_code().hex() + "\n")
    return len(cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    print(f"Verified {build_fixture(args.out, samples=args.samples)} experiment transactions")


if __name__ == "__main__":
    main()
