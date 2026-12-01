"""E2 on a four-input BSV settlement with its verifier at vin 1.

The Script consumes four (wire txid, uint32 vout, uint32 sequence) rows and
one to five (satoshis, lock bytes) rows.  Its descriptor carries integers as
ScriptNum. Script constructs the exact Bitcoin outpoint, sequence and TxOut
bytes. No precomputed list or list hash is accepted in their place.

The supplied preimage must be the same stack item authenticated by E1 on the
executing transaction. This predicate alone does not invoke CHECKSIG, prove
UTXO existence, validate owners, or classify output locks. As a standalone
predicate it consumes its complete witness and leaves one success flag.
"""

from functools import lru_cache
import json
from pathlib import Path

from fourthgraph.bsv.script import asm, number, push
from tx_engine import Context, Script


VIN_COUNT = 4
VERIFIER_VIN = 1
MAX_VOUTS = 5
MAX_MONEY = 2_100_000_000_000_000
CHAIN_GANG = "74676b9c002c452e7f21a9ed9265f4972bef03f6"
WITNESS_FIELDS = (
    ["preimage", "output_count"]
    + [f"{field}{n}" for n in range(VIN_COUNT) for field in ("txid", "vout", "seq")]
    + [f"{field}{n}" for n in range(MAX_VOUTS) for field in ("sat", "lock")]
)


def _pick(field, extra):
    """Copy a descriptor item, counting temporary stack items above it."""
    return number(len(WITNESS_FIELDS) - 1 - WITNESS_FIELDS.index(field) + extra) + asm("OP_PICK")


def _require_size(width):
    return asm("OP_SIZE") + number(width) + asm("OP_NUMEQUALVERIFY")


def _range(upper):
    return asm("OP_DUP OP_0") + number(upper + 1) + asm("OP_WITHIN OP_VERIFY")


def _unsigned_le(width):
    # The extra byte holds the positive ScriptNum sign. Remove only after
    # verifying the value fits in the requested unsigned width.
    return number(width + 1) + asm("OP_NUM2BIN") + number(width) + asm("OP_SPLIT OP_DROP")


def _compact_size():
    # Input is OP_SIZE of the actual Script, never a separately supplied
    # descriptor length. The bounded profile supports CompactSize through FE.
    return (
        asm("OP_DUP") + number(253) + asm("OP_LESSTHAN OP_IF") + _unsigned_le(1)
        + asm("OP_ELSE OP_DUP") + number(65536) + asm("OP_LESSTHAN OP_IF")
        + _unsigned_le(2) + push(b"\xfd") + asm("OP_SWAP OP_CAT OP_ELSE")
        + _range(0xFFFFFFFF) + _unsigned_le(4) + push(b"\xfe")
        + asm("OP_SWAP OP_CAT OP_ENDIF OP_ENDIF")
    )


def _outpoint(n, extra):
    return (
        _pick(f"txid{n}", extra) + _require_size(32)
        + _pick(f"vout{n}", extra + 1) + _range(0xFFFFFFFF) + _unsigned_le(4)
        + asm("OP_CAT")
    )


def _seq(n, extra):
    return _pick(f"seq{n}", extra) + _range(0xFFFFFFFF) + _unsigned_le(4)


def _pre_field(start, width, extra):
    return _pick("preimage", extra) + number(start) + number(width) + asm("OP_SUBSTR")


def _equals_field(start, width):
    # One reconstructed byte string is already above the descriptor.
    return _pre_field(start, width, 1) + asm("OP_EQUALVERIFY")


def _output(n):
    # One temporary accumulator is present in either branch. Unused slots
    # must be the canonical (0, empty) padding, and contribute no bytes.
    return (
        _pick("output_count", 1) + number(n) + asm("OP_GREATERTHAN OP_IF")
        + _pick(f"sat{n}", 1) + _range(MAX_MONEY) + _unsigned_le(8)
        + _pick(f"lock{n}", 2) + asm("OP_SIZE") + _compact_size()
        + asm("OP_SWAP OP_CAT OP_CAT OP_ELSE")
        + _pick(f"sat{n}", 1) + asm("OP_0 OP_EQUALVERIFY")
        + _pick(f"lock{n}", 1) + asm("OP_0 OP_EQUALVERIFY OP_0 OP_ENDIF OP_CAT")
    )


@lru_cache(maxsize=MAX_VOUTS + 1)
def build_e2(output_count=None):
    """Compile one 1..5-output Script, optionally requiring a fixed count."""
    if output_count is not None and (type(output_count) is not int or not 1 <= output_count <= MAX_VOUTS):
        raise ValueError("output count must be in 1..5")
    code = bytearray(_pick("preimage", 0) + _require_size(158) + asm("OP_DROP"))
    for start, value in ((0, b"\x02\x00\x00\x00"), (104, b"\x01\xac"),
                         (150, bytes(4)), (154, b"\x41\x00\x00\x00")):
        code.extend(_pre_field(start, len(value), 0) + push(value) + asm("OP_EQUALVERIFY"))
    code.extend(_pick("output_count", 0) + number(1) + number(MAX_VOUTS + 1) + asm("OP_WITHIN OP_VERIFY"))
    if output_count is not None:
        code.extend(_pick("output_count", 0) + number(output_count) + asm("OP_NUMEQUALVERIFY"))
    code.extend(_outpoint(VERIFIER_VIN, 0) + _equals_field(68, 36))
    code.extend(_seq(VERIFIER_VIN, 0) + _equals_field(114, 4))
    for encoder, start in ((_outpoint, 4), (_seq, 36)):
        code.extend(number(0))
        for n in range(VIN_COUNT):
            code.extend(encoder(n, 1) + asm("OP_CAT"))
        code.extend(asm("OP_HASH256") + _equals_field(start, 32))
    code.extend(number(0))
    for n in range(MAX_VOUTS):
        code.extend(_output(n))
    code.extend(asm("OP_HASH256") + _equals_field(118, 32))
    code.extend(asm("OP_2DROP") * (len(WITNESS_FIELDS) // 2))
    if len(WITNESS_FIELDS) % 2:
        code.extend(asm("OP_DROP"))
    return bytes(code + asm("OP_1"))


def e2_witness(vins, vouts, preimage):
    """Push the structured integer and byte fields in E2's documented order."""
    if len(vins) != VIN_COUNT or not 1 <= len(vouts) <= MAX_VOUTS:
        raise ValueError("expected four inputs and one to five outputs")
    fields = [push(preimage), number(len(vouts))]
    for txid, index, sequence in vins:
        fields.extend((push(txid), number(index), number(sequence)))
    for sats, lock in list(vouts) + [(0, b"")] * (MAX_VOUTS - len(vouts)):
        fields.extend((number(sats), push(lock)))
    return b"".join(fields)


def _evaluate(lock, witness):
    vm = Context(script=Script(witness), lock_script=Script(lock), tx_version=2)
    return bool(vm.evaluate(quiet=True) and vm.get_stack().size() == 1 and vm.get_altstack().size() == 0)


def e2_accepts(vins, vouts, preimage):
    """Run the generic bounded Script on an ordered four-vin settlement."""
    try:
        witness = e2_witness(vins, vouts, preimage)
    except (ValueError, OverflowError):
        return False
    return _evaluate(build_e2(), witness)


def _historical_replay():
    """No signed controls. All negative cases change only a component input."""
    from hashlib import sha256
    from fourthgraph.benchmark.validation import chain_metadata
    from fourthgraph.bsv.transaction import Output, Transaction, hash256, preimage_forkid

    assert chain_metadata()["commit"] == CHAIN_GANG
    base = Path("/workspace/spv-token-slim-confirm/b-compact/node")
    result = {"chain_gang": CHAIN_GANG, "generic_script_bytes": len(build_e2()),
              "generic_script_sha256": sha256(build_e2()).hexdigest(), "signed_payments": {}}
    for filename in ("payment.bin", "payment_changed.bin"):
        tx = Transaction.parse((base / filename).read_bytes())
        # The last push in the genuine ScriptSig is the complete preimage.
        push_pre = tx.inputs[VERIFIER_VIN].script[-160:]
        assert push_pre[:2] == b"\x4c\x9e"
        p = push_pre[2:]
        assert p == preimage_forkid(tx, VERIFIER_VIN, 10000, b"\xac", 0x41)
        ins = [(i.txid, i.vout, i.sequence) for i in tx.inputs]
        outs = [(o.value, o.script) for o in tx.outputs]
        assert e2_accepts(ins, outs, p)
        assert _evaluate(build_e2(len(outs)), e2_witness(ins, outs, p))
        result["signed_payments"][filename] = {"txid": tx.txid(), "hashOutputs": p[118:150].hex()}

    wrong_seq = ins.copy()
    wrong_seq[0] = (*wrong_seq[0][:2], wrong_seq[0][2] - 1)
    wrong_script = [*outs[:-1], (outs[-1][0], outs[-1][1][:-1])]
    attempts = {
        "outpoint_order": (list(reversed(ins)), outs, p),
        "sequence_value": (wrong_seq, outs, p),
        "changed_script_bytes": (ins, wrong_script, p),
        "missing_output": (ins, outs[:-1], p),
        "extra_output": (ins, [*outs, outs[0]], p),
        "reordered_outputs": (ins, list(reversed(outs)), p),
        "sighash_flag": (ins, outs, p[:154] + bytes([0xC1]) + p[155:]),
        "verifier_outpoint": (ins, outs, p[:68] + bytes(36) + p[104:]),
        "verifier_sequence": (ins, outs, p[:114] + bytes(4) + p[118:]),
        "negative_satoshis": (ins, [(-1, outs[0][1]), *outs[1:]], p),
    }
    result["inert_rejections"] = [name for name, args in attempts.items() if not e2_accepts(*args)]
    assert len(result["inert_rejections"]) == len(attempts)
    # The last descriptor slot is inactive in both historical fixtures. Fill
    # only a VM witness field; the actual Bitcoin list hashes remain unchanged.
    original_witness = e2_witness(ins, outs, p)
    assert original_witness[-2:] == number(0) + push(b"")
    for label, suffix in (("inactive_value", number(1) + push(b"")),
                          ("inactive_script", number(0) + push(b"x"))):
        assert not _evaluate(build_e2(), original_witness[:-2] + suffix)
        result["inert_rejections"].append(label)

    # Inert byte lists with independent 4thGraph Output.serialize hashes.
    # These preimages have no signature. Do not construct or execute a tx.
    result["diagnostic_output_counts"] = []
    for n in range(1, MAX_VOUTS + 1):
        rows = [(j, bytes(length)) for j, length in enumerate((0, 252, 253, 65535, 65536)[:n])]
        ordered_hash = hash256(b"".join(Output(sats, script).serialize() for sats, script in rows))
        diagnostic = p[:118] + ordered_hash + p[150:]
        assert e2_accepts(ins, rows, diagnostic)
        result["diagnostic_output_counts"].append(n)
    result["diagnostic_script_lengths"] = [0, 252, 253, 65535, 65536]
    result["scope"] = "E2 checks its supplied preimage. E1 authenticates that same value under the actual verifier input CHECKSIG."
    return result


if __name__ == "__main__":
    print(json.dumps(_historical_replay(), indent=2))
