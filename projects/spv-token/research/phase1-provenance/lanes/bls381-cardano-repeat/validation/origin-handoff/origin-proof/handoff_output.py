"""VM checks for a signed producer descriptor and the Origin effect over the same rows."""

from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from time import perf_counter

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Transaction, hash256
from tx_engine import Context, Script


HERE = Path(__file__).resolve().parent
WORKSPACE = Path(os.environ.get("SPV_WORKSPACE", "/workspace"))
ARCHIVE = WORKSPACE / "4thGraph-spv-stage1-research"
sys.path[:0] = [str(WORKSPACE / "spv-token-b-direct-enforced/script"),
                str(ARCHIVE / "projects/groth16/reference"), str(ARCHIVE)]
from integrated import Stack

RULE = sha256(b"4thGraph/provenance-lab/rules/v1").digest()
ASSET = sha256(b"4thGraph/provenance-lab/test-asset/v1").digest()
ANCHOR = bytes.fromhex("2168a82df7f48550665fc3c6fba22c260d7546e6c0e442b0f5b92f161b0e6946")[::-1]
EXPECTED_TXID = bytes.fromhex("505938894bc68b7f7b4d939dc4189d2a0ea1417408ddd4cff41b815904ec7db2")[::-1]
TAG = b"4GL1/BLS381/origin-2x2/v1"
FIELDS = ("op0", "unlock0", "op1", "unlock1", "in0", "in1", "out0", "out1", "selected")
PREFIX = b"\x4c\x514GL1\x02" + RULE + ASSET


def add_int(b, item, offset, width):
    b.gather((item, offset, width), b"\0")
    b.op("OP_BIN2NUM", 1)


def add_effect_words(b):
    b.num(int.from_bytes(TAG, "big"))
    for identifier in (ANCHOR, ASSET):
        for offset in (0, 16):
            b.num(int.from_bytes(identifier[offset:offset + 16], "little"))
    for side in ("in", "out"):
        for i in (0, 1):
            if side == "in":
                for offset, width in ((0, 16), (16, 16), (32, 4)):
                    add_int(b, f"op{i}", offset, width)
            else:
                b.num(i)
            item = f"{side}{i}"
            for offset, width in ((0, 8), (8, 8), (16, 4)):
                add_int(b, item, offset, width)
            b.num(2)
            for offset, width in ((20, 1), (21, 16), (37, 16)):
                add_int(b, item, offset, width)


def emit_handoff(b):
    for name, size in zip(FIELDS, (36, 73, 36, 73, 53, 53, 53, 53, 36), strict=True):
        b.get(name)
        b.size_eq(size)
    for i in (0, 1):
        row = f"out{i}"
        b.gather((row, 0, 8), b"\x77" + PREFIX, (row, 8, 12), b"\x75\x21", (row, 20, 33), b"\xac")
        b.bind(f"txout{i}")
    sequence = b"\xff" * 4
    b.gather(bytes.fromhex("0200000002"), "op0", b"\x49", "unlock0", sequence,
             "op1", b"\x49", "unlock1", sequence + b"\x02", "txout0", "txout1", bytes(4))
    b.op("OP_HASH256", 1)
    b.gather(("selected", 0, 32))
    b.verifyeq()
    b.gather(("selected", 32, 4))
    b.push(bytes(4))
    b.op("OP_EQUAL", 2)
    b.op("OP_IF", 1, 0)
    yes, no = Stack(b.stack), Stack(b.stack)
    yes.get("out0")
    no.equal(("selected", 32, 4), b"\x01\0\0\0")
    no.get("out1")
    b.emit(bytes(yes.code) + asm("OP_ELSE") + bytes(no.code) + asm("OP_ENDIF"))
    b.bind("selected_state")


def build(effect=None, expected=None):
    b = Stack(FIELDS)
    emit_handoff(b)
    if effect is not None:
        calculate_effect(b, effect)
        b.num(expected)
        b.op("OP_NUMEQUALVERIFY", 2, 0)
    b.get("selected_state")
    b.op("OP_TOALTSTACK", 1, 0)
    while b.stack:
        b.drop()
    b.op("OP_FROMALTSTACK", 0)
    return bytes(b.code)


def calculate_effect(b, effect):
    add_effect_words(b)
    b.emit(effect, 41, 1)
    b.bind("effect")


def descriptor(index, directory=HERE / "results"):
    cardano = Path(os.environ.get("ORIGIN_CARDANO", WORKSPACE / "spv-token-recursive-handoff/cardano"))
    raw = (cardano / "mixed-fixture/join.bin").read_bytes()
    assert hash256(raw) == EXPECTED_TXID
    tx = Transaction.parse(raw)
    opening = json.loads((directory / "opening.json").read_text())

    def from_receipt(row):
        _, _, _, sats, qty, rev, kind, parity, lo, hi = map(int, row)
        assert kind == 2
        return (sats.to_bytes(8, "little") + qty.to_bytes(8, "little") + rev.to_bytes(4, "little")
                + bytes([parity]) + lo.to_bytes(16, "little") + hi.to_bytes(16, "little"))

    def from_output(out):
        assert out.script[:71] == PREFIX and len(out.script) == 119
        return out.value.to_bytes(8, "little") + out.script[71:83] + out.script[85:118]

    fields = (*(item for vin in tx.inputs for item in (vin.outpoint(), vin.script)),
              *map(from_receipt, opening["Inputs"]), *map(from_output, tx.outputs),
              EXPECTED_TXID + index.to_bytes(4, "little"))
    return tx, fields


def evaluate(lock, args):
    vm = Context(script=Script(b"".join(map(push, args))), lock_script=Script(lock), tx_version=2)
    if not vm.evaluate(quiet=True):
        return None
    return [bytes(vm.get_stack()[i]) for i in range(vm.get_stack().size())]


def main():
    assert chain_metadata()["commit"] == CONTEXT_PIN
    report = {}
    raw = build()
    from mimc_effect import effect_script
    scalar = int(json.loads((HERE / "results/measured.json").read_text())["scalar"])
    for scope, lock in (("wire_only", raw), ("wire_and_expected_effect", build(effect_script(), scalar))):
        selected = []
        start = perf_counter()
        for i in (0, 1):
            tx, fields = descriptor(i)
            result = evaluate(lock, fields)
            assert result == [fields[6 + i]], (scope, i)
            selected.append({"outpoint": f"{tx.txid()}:{i}", "units": int.from_bytes(result[0][8:16], "little")})
        ms = (perf_counter() - start) * 1000
        _, args = descriptor(0)
        errors = {"wrong_hash": (*args[:-1], bytes(36)),
                  "out_of_range_vout": (*args[:-1], args[-1][:-4] + b"\x02\0\0\0"),
                  "swapped_output_descriptions": (*args[:6], args[7], args[6], args[-1]),
                  "changed_opaque_unlock": (args[0], b"\0" + args[1][1:], *args[2:])}
        if scope != "wire_only":
            errors["changed_claimed_input_quantity"] = (*args[:4], args[4][:8] + b"\x1a" + args[4][9:], *args[5:])
        assert all(evaluate(lock, err) is None for err in errors.values()), scope
        report[scope] = {"script_bytes": len(lock), "two_runs_ms_with_opening": ms,
                         "selected": selected, "inert_rejections": sorted(errors)}
    print(json.dumps({"scope": "VM checks expected txid:vout and optionally same-row BLS effect; no proof verifier inside this fixture",
                      "chain_gang": CONTEXT_PIN, "results": report}, indent=2))


if __name__ == "__main__":
    main()
