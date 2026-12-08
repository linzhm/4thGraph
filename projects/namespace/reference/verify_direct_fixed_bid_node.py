"""Recheck the archived direct BID inputs on an isolated BSV regtest node.

This is an explicit-prevout Script check, not a new mined transaction, chain
inclusion, current UTXO or a public-window proof. Fixture keys are test-only.
"""
import json
import lzma
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from namespace_project.direct_fixed_bid import prepare_bid, script, tx
from namespace_project.direct_fixed_source import compile_source
from verify_node import FLAGS, IMAGE, NODE_ARGS, node


HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "direct-fixed-experiment" / "bid-fixture.json.xz"
PROFILE = FIXTURE.parent / "public-profile.json"
FIXTURE_SHA = "ea7404ce34dfc383a30e12f528114babd0c3f9978f561c3c68ec712dac79748c"
RAW_SHA = "97273935bd32efa837aa6715f8b84bdc0c45d320792cb1a070c5c3e81323e636"


def load_fixture():
    compressed = FIXTURE.read_bytes()
    if sha256(compressed).hexdigest() != FIXTURE_SHA:
        raise ValueError("fixture digest differs from the approved value")
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
    raw = decoder.decompress(compressed, max_length=1_000_000)
    if not decoder.eof or decoder.unused_data or sha256(raw).hexdigest() != RAW_SHA:
        raise ValueError("invalid bounded fixture")
    return json.loads(raw)


def main():
    fixture = load_fixture()
    profile = json.loads(PROFILE.read_bytes())
    policy = compile_source(bytes.fromhex(profile["chain_id"]),
                            [bytes.fromhex(x) for x in profile["prefix_payees"]])
    parsed = {name: tx.Transaction.parse(bytes.fromhex(fixture["confirmed"][name]["transaction_hex"]))
              for name in ("root", "open_mo", "bid_mo")}
    if any(item.txid() != fixture["confirmed"][name]["txid"] for name, item in parsed.items()):
        raise ValueError("fixture transaction ID differs from its bytes")
    funding, previous, actual = (parsed[name] for name in ("root", "open_mo", "bid_mo"))
    old, new = previous.outputs[0].script[2:139], actual.outputs[0].script[2:139]
    quote, vout = int.from_bytes(new[85:93], "little"), actual.inputs[2].vout
    fee = funding.outputs[vout].value - quote
    prepared = prepare_bid(policy, previous.serialize(), funding.serialize(), vout, old[33:53] + old[85:93],
                           bidder=new[33:53], zone=new[53:85], quote=quote,
                           prefix_payees=tuple(bytes.fromhex(x) for x in profile["prefix_payees"]),
                           min_fee_sats=fee, max_fee_sats=fee)
    reconstructed = prepared.transaction.with_script(0, prepared.covenant_script_sigs[0])
    reconstructed = reconstructed.with_script(1, prepared.covenant_script_sigs[1])
    reconstructed = reconstructed.with_script(2, actual.inputs[2].script)
    if reconstructed.serialize() != actual.serialize():
        raise ValueError("constructed transaction differs from the archived transaction")

    # Recompute both covenant preimages for an altered payment; stale wallet
    # authorization is intentionally not used as the sole rejection reason.
    altered_outputs = list(prepared.transaction.outputs)
    changed = altered_outputs[3]
    altered_outputs[3] = tx.Output(changed.value - 1, changed.script)
    last = altered_outputs[-1]
    altered_outputs[-1] = tx.Output(last.value + 1, last.script)
    mutant = tx.Transaction(prepared.transaction.inputs, tuple(altered_outputs))
    for index, witness in enumerate(prepared.covenant_script_sigs):
        pushes = tuple(script.script_operations(witness))
        if len(pushes) != 3:
            raise ValueError("expected the direct covenant witness layout")
        replacement = tx.preimage_forkid(mutant, index, previous.outputs[index].value, policy.auction_code, 0x41)
        mutant = mutant.with_script(index, pushes[0] + pushes[1] + script.push(replacement))
    mutant = mutant.with_script(2, actual.inputs[2].script)
    signature = bytearray(actual.inputs[2].script)
    signature[len(signature) // 2] ^= 1
    variants = (("archived", reconstructed, ("ok", "ok", "ok")),
                ("altered_wallet_signature", reconstructed.with_script(2, bytes(signature)), ("ok", "ok", "error")),
                ("missing_wallet_signature", reconstructed.with_script(2, b""), ("ok", "ok", "error")),
                ("altered_ordered_payments", mutant, ("error", "error", "error")))
    results = []
    with TemporaryDirectory(prefix="namespace-direct-bid-node-") as path:
        with node(Path(path).resolve()) as (rpc, version):
            # Large covenants exceed common process-argument limits: send RPC
            # arguments over stdin instead of embedding raw transactions in argv.
            container_id = rpc.container_id
            for label, candidate, expected in variants:
                parents = ((previous, fixture["confirmed"]["open_mo"]["height"]),
                           (previous, fixture["confirmed"]["open_mo"]["height"]),
                           (funding, fixture["confirmed"]["root"]["height"]))
                inputs = []
                for index, (item, (parent, height)) in enumerate(zip(candidate.inputs, parents, strict=True)):
                    if item.txid != parent.txid_wire() or not 0 <= item.vout < len(parent.outputs):
                        raise ValueError("actual previous transaction differs from the candidate input")
                    output = parent.outputs[item.vout]
                    inputs.append({"tx": candidate.serialize().hex(), "n": index, "flags": FLAGS,
                                   "reportflags": True, "txo": {"lock": output.script.hex(), "value": output.value,
                                                                "height": height}})
                request = json.dumps(inputs, separators=(",", ":")) + "\nfalse\n5000\n"
                command = ["container", "exec", "--interactive", container_id, "bitcoin-cli", "-regtest",
                           "-datadir=/data", "-stdin", "verifyscript"]
                raw = subprocess.run(command, input=request, text=True, capture_output=True,
                                     check=True, timeout=90).stdout
                outcome = json.loads(raw)
                got = tuple(item.get("result") for item in outcome)
                if got != expected or any(item.get("flags") != FLAGS for item in outcome):
                    raise ValueError(f"{label}: unexpected Script verdict {got}")
                if label == "missing_wallet_signature" and "stack size" not in outcome[2].get("description", ""):
                    raise ValueError("missing signature was not rejected by the wallet Script")
                if label == "altered_ordered_payments" and any(
                        "OP_EQUALVERIFY" not in item.get("description", "") for item in outcome[:2]):
                    raise ValueError("payment mutation was not rejected by both covenant inputs")
                results.append({"case": label, "txid": candidate.txid(), "bytes": len(candidate.serialize()),
                                "input_verdicts": got,
                                "inputs": outcome})
    print(json.dumps({"status": "pass", "node": version, "image": IMAGE, "node_arguments": NODE_ARGS,
                      "scope": "explicit-prevout Script verification; no new mining or currentness",
                      "fixture_sha256": FIXTURE_SHA, "results": results}, indent=2))


if __name__ == "__main__":
    main()
