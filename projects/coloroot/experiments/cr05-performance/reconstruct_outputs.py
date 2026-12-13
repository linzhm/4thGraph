"""Reuse the witnessed managed covenant when constructing ordered TxOuts."""

from fourthgraph.bsv.script import asm, number, push, script_operations
from fourthgraph.bsv.transaction import Transaction, hash256


def _push_data(operation: bytes) -> bytes:
    opcode = operation[0]
    if opcode > 78:
        raise ValueError("expected a push-only CR05 witness")
    header = 1 if opcode <= 75 else (2, 3, 5)[opcode - 76]
    payload = operation[header:]
    if push(payload) != operation:
        raise ValueError("expected canonical data pushes in the original witness")
    return payload


def reconstruct_ordered_unlock(tx: Transaction, vin: int, *, verifier_parent_program: bytes | None = None,
                               edition: int = 5) -> bytes:
    """Build the original witness stack with one copy of the shared covenant bytes.

    An optional verifier parent program must leave exactly the original parent
    bytes on top of the stack. It runs before the preimage uses the altstack.
    """
    if tx.version != 2 or type(vin) is not int or not 0 <= vin < len(tx.inputs) - 2 or edition not in (5, 6):
        raise ValueError("expected an actual CR05 or CR06 holder vin in a version-2 transaction")
    fields = tuple(script_operations(tx.inputs[vin].script))
    if len(fields) != 8:
        raise ValueError("expected the original eight CR05 witness fields")
    payloads = tuple(map(_push_data, fields))
    ordered, preimage = payloads[4], payloads[-1]
    if ordered != b"".join(output.serialize() for output in tx.outputs) or hash256(ordered) != preimage[-40:-8]:
        raise ValueError("ordered witness bytes or preimage commitment differ from the transaction")

    width = int.from_bytes(preimage[105:107], "little")
    if preimage[104:105] != b"\xfd" or width < 253 or len(preimage) != 159 + width:
        raise ValueError("expected the CR05 preimage's canonical CompactSize scriptCode")
    code = preimage[107:107 + width]
    state_prefix = b"\x4c\xaaCR" + bytes((edition,))
    restore_code = (asm("OP_FROMALTSTACK OP_DUP OP_TOALTSTACK") + number(107) + asm("OP_SPLIT OP_NIP")
                    + number(width) + asm("OP_SPLIT OP_DROP OP_CAT"))
    parts = []
    colored = 0
    for output in tx.outputs:
        raw = output.serialize()
        if len(output.script) == 173 + width and output.script.startswith(state_prefix) and raw.endswith(code):
            parts.append(push(raw[:-width]) + restore_code)
            colored += 1
        else:
            parts.append(push(raw))
    if colored not in (1, 2):
        raise ValueError("expected one or two CR05 outputs with the preimage's covenant suffix")

    parent = fields[3] if verifier_parent_program is None else verifier_parent_program
    constructed = parts[0] + b"".join(part + asm("OP_CAT") for part in parts[1:])
    return (b"".join(fields[:3]) + parent + fields[-1] + asm("OP_TOALTSTACK")
            + constructed + b"".join(fields[5:-1]) + asm("OP_FROMALTSTACK"))
