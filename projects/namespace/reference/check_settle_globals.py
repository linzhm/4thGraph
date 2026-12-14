"""Compare Script-computed globals with the typed two-BID receipt oracle."""
import json
import sys
from hashlib import sha256
from pathlib import Path

from tx_engine import Context, Script

from check_history_input import ROOT, ScriptBuilder, require, script, tx
from check_history_v8 import IMAGE


def check(graph, directory):
    wire = json.loads(graph.read_bytes())["source_wire"]
    tip, settle = (tx.Transaction.parse(bytes.fromhex(raw)) for raw in wire[-2:])
    journal = (directory / "frontier").read_bytes()
    require(sha256(journal).hexdigest() ==
            "20e06e62298a586be27aa9108f6a2ae01853eac6f615aa454c6b858871bc05f2",
            "expected the public two-BID frontier")
    oracle = (directory / "verified-globals").read_bytes()
    code = ScriptBuilder.from_file(ROOT / "forth/settle-v8-globals.fth",
                                   bindings={"image-id": IMAGE}).emit("settle-v8-globals", b"")
    for role in (0, 1):
        coin = tip.outputs[role]
        state = coin.script[2:139]
        auction = coin.script[140:]
        require(coin.script == script.push(state) + b"\xab" + auction and state[0] == role,
                "wrong pair lock")
        require(sha256(auction).digest() == journal[104:136], "wrong auction code")
        image = tx.preimage_forkid(settle, role, coin.value, auction, 0x41)
        require(image[68:104] == tx.Input(tip.txid_wire(), role).outpoint()
                and settle.inputs[role].script.endswith(script.push(image)), "wrong ALL witness")

        def evaluate(candidate):
            program = script.push(candidate) + script.push(image) + script.push(state) + code
            context = Context(script=Script(program))
            if context.evaluate_core():
                return context.get_stack().to_stack()
            return None

        require(evaluate(journal) == [image, state, oracle], "wrong globals or altered native stack")
        old = tx.Transaction.parse(bytes.fromhex(wire[-4]))
        require(old.txid_wire() != tip.txid_wire(), "unchanged tip")
        require(evaluate(journal[:212] + old.txid_wire() + journal[244:]) is None, "old BID")
        loser = old.outputs[0].script[35:55]
        require(loser != journal[308:328], "unchanged winner")
        require(evaluate(journal[:308] + loser + journal[328:]) is None, "wrong winner")
        # Context changes affect the claim even before a trust anchor is installed.
        for offset in (136, 436):
            changed = bytearray(journal)
            changed[offset] ^= 1
            stack = evaluate(bytes(changed))
            require(stack and stack[-1] != oracle, "unchanged claim for changed root/name")
        require(evaluate(b"") is None, "empty journal")
    print(f"Both roles match {len(oracle)} bytes. Fragment only ({len(code)} bytes).")


if __name__ == "__main__":
    check(Path(sys.argv[1]), Path(sys.argv[2]))
