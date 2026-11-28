"""Two-input Script settlement with a payer-funded preparation output.

This control authenticates full direct transactions. Its settlement witness
contains those transactions, including their witnesses, when re-spent.
"""

from hashlib import sha256

from covenant_backtrace import (ISSUANCE_AMOUNTS, TOKEN_SATS, _current_prevouts,
                               _positive_quantity, _prevouts, _slice, _unsigned)
from mimo_verifier import _compact_size, _pick, _split, _take_output_script
from route_a_funding import reconstruction_script
from shared.script import asm, number, push
from shared.transaction import Output, Transaction, amount, blob, compact, hash256, preimage_all
from transfer import COMPACT_SCRIPTCODE, compact_verifier_binding, verifier_input_script_hash


PREFIX = push(b"BSV/CCTP/prepared-batch/v1\0") + asm("OP_DROP") + b"\x08"
AFTER_QUANTITY = asm("OP_DROP OP_DEPTH OP_4 OP_NUMEQUALVERIFY") + verifier_input_script_hash() + b"\x20"
AFTER_POLICY = asm("OP_EQUALVERIFY") + b"\x21"
SUFFIX = asm("OP_CHECKSIG")
QUANTITY_OFFSET = len(PREFIX)
POLICY_OFFSET = QUANTITY_OFFSET + 8 + len(AFTER_QUANTITY)
OWNER_OFFSET = POLICY_OFFSET + 32 + len(AFTER_POLICY)
TOKEN_SIZE = OWNER_OFFSET + 33 + len(SUFFIX)
LEAF_DOMAIN = b"BSV/CCTP/prepared-batch-slot/v1\0"


def token_output(digest, units, owner):
    if len(digest) != 32 or not 0 < units < 2**64 or len(owner) != 33 or owner[0] not in (2, 3):
        raise ValueError("invalid batch token state")
    return Output(TOKEN_SATS, PREFIX + units.to_bytes(8, "little") + AFTER_QUANTITY
                  + digest + AFTER_POLICY + owner + SUFFIX)


def token_state(output, digest):
    units = int.from_bytes(output.script[QUANTITY_OFFSET:QUANTITY_OFFSET + 8], "little")
    owner = output.script[OWNER_OFFSET:OWNER_OFFSET + 33]
    if output != token_output(digest, units, owner):
        raise ValueError("wrong batch token policy")
    return units, owner


def _validate_token():
    """Consume [script, policy digest], leave the positive token quantity."""
    return (
        asm("OP_OVER OP_SIZE") + number(TOKEN_SIZE) + asm("OP_NUMEQUALVERIFY OP_DROP")
        + asm("OP_OVER") + _slice(0, QUANTITY_OFFSET) + push(PREFIX) + asm("OP_EQUALVERIFY")
        + asm("OP_OVER") + _slice(QUANTITY_OFFSET + 8, len(AFTER_QUANTITY))
        + push(AFTER_QUANTITY) + asm("OP_EQUALVERIFY")
        + asm("OP_OVER") + _slice(POLICY_OFFSET + 32, len(AFTER_POLICY))
        + push(AFTER_POLICY) + asm("OP_EQUALVERIFY")
        + asm("OP_OVER") + _slice(POLICY_OFFSET, 32) + asm("OP_EQUALVERIFY")
        + asm("OP_DUP") + _slice(OWNER_OFFSET, 1) + _unsigned() + asm("OP_2 OP_4 OP_WITHIN OP_VERIFY")
        + asm("OP_DUP") + _slice(OWNER_OFFSET + 33, len(SUFFIX)) + push(SUFFIX) + asm("OP_EQUALVERIFY")
        + _slice(QUANTITY_OFFSET, 8) + _positive_quantity()
    )


def _input_cursor(vin_count, vout_count):
    """Consume a raw serialization and leave the first output cursor."""
    skip_input = (
        _split(36) + asm("OP_NIP") + _compact_size() + asm("OP_SPLIT OP_NIP OP_4 OP_SPLIT OP_NIP")
    )
    return (
        asm("OP_4 OP_SPLIT OP_NIP") + _compact_size() + number(vin_count) + asm("OP_NUMEQUALVERIFY")
        + skip_input * vin_count + _compact_size() + number(vout_count) + asm("OP_NUMEQUALVERIFY")
    )


def _select_token(vin_count, vout_count):
    """Consume [raw direct parent, vout], leave the exact selected lock."""
    check_index = asm("OP_0 OP_NUMEQUALVERIFY")
    if vout_count == 2:
        check_index = (
            asm("OP_DUP OP_0 OP_2 OP_WITHIN OP_VERIFY OP_IF") + _take_output_script() + asm("OP_NIP OP_ENDIF")
        )
    return (
        asm("OP_TOALTSTACK") + _input_cursor(vin_count, vout_count)
        + asm("OP_FROMALTSTACK") + check_index + _split(8) + asm("OP_SWAP")
        + push(amount(TOKEN_SATS)) + asm("OP_EQUALVERIFY") + _compact_size() + asm("OP_SPLIT OP_DROP")
    )


def _open_mint(root_txid):
    # [prior prep (empty), parent, actual token outpoint, D, units]
    amount_cases = b""
    for vout, units in enumerate(ISSUANCE_AMOUNTS[:-1]):
        amount_cases += (
            asm("OP_DUP") + number(vout) + asm("OP_NUMEQUAL OP_IF OP_DROP OP_DUP")
            + number(units) + asm("OP_NUMEQUALVERIFY OP_ELSE")
        )
    amount_cases += (
        number(len(ISSUANCE_AMOUNTS) - 1) + asm("OP_NUMEQUALVERIFY OP_DUP")
        + number(ISSUANCE_AMOUNTS[-1]) + asm("OP_NUMEQUALVERIFY")
        + asm("OP_ENDIF") * (len(ISSUANCE_AMOUNTS) - 1)
    )
    return (
        _pick(4) + push(b"") + asm("OP_EQUALVERIFY") + _pick(3) + _slice(5, 36) + _split(32)
        + asm("OP_SWAP") + push(root_txid) + asm("OP_EQUALVERIFY") + _unsigned() + amount_cases
    )


def _open_predecessor():
    # [prior prep, parent, actual token outpoint, D, units]
    return (
        _pick(4) + asm("OP_HASH256") + push(bytes(4)) + asm("OP_CAT")
        + _pick(4) + _slice(5, 36) + asm("OP_EQUALVERIFY")
        + _pick(4) + _input_cursor(1, 1) + _split(8) + asm("OP_NIP OP_SIZE OP_4 OP_SUB OP_SPLIT OP_DROP OP_SHA256")
        + _pick(2) + asm("OP_EQUALVERIFY")
    )


def _flexible_parent_output():
    # [parent, selected vout]. Consume exactly 2 or 3 vin and bound vout by
    # the actual output count before advancing over a possible first output.
    skip = _split(36) + asm("OP_NIP") + _compact_size() + asm("OP_SPLIT OP_NIP OP_4 OP_SPLIT OP_NIP")
    return (
        asm("OP_TOALTSTACK OP_4 OP_SPLIT OP_NIP") + _compact_size()
        + asm("OP_DUP OP_2 OP_4 OP_WITHIN OP_VERIFY OP_3 OP_NUMEQUAL OP_TOALTSTACK")
        + skip + skip + asm("OP_FROMALTSTACK OP_IF") + skip + asm("OP_ENDIF")
        + _compact_size() + asm("OP_DUP OP_1 OP_3 OP_WITHIN OP_VERIFY OP_FROMALTSTACK")
        + asm("OP_TUCK OP_GREATERTHAN OP_VERIFY OP_IF") + _take_output_script() + asm("OP_NIP OP_ENDIF")
        + _split(8) + asm("OP_SWAP") + push(amount(TOKEN_SATS)) + asm("OP_EQUALVERIFY")
        + _compact_size() + asm("OP_SPLIT OP_DROP")
    )


def _parent_quantity(root_txid, *, flexible=False):
    """Consume [prior prep, direct parent, actual outpoint, D]."""
    prior_output = _flexible_parent_output() if flexible else _select_token(3, 2)
    parent_opening = _pick(2) + _pick(2) + _slice(32, 4) + _unsigned()
    return (
        _pick(2) + asm("OP_HASH256") + _pick(2) + _slice(0, 32) + asm("OP_EQUALVERIFY")
        + _pick(2) + _slice(4, 1) + push(b"\x01") + asm("OP_EQUAL OP_IF")
        + parent_opening + _select_token(1, 1) + asm("OP_OVER") + _validate_token() + _open_mint(root_txid)
        + asm("OP_ELSE")
        + parent_opening + prior_output + asm("OP_OVER") + _validate_token() + _open_predecessor()
        + asm("OP_ENDIF OP_TOALTSTACK OP_2DROP OP_2DROP OP_FROMALTSTACK")
    )


def _build_output():
    """Consume [quantity8 || owner33, D], leave canonical TxOut serialization."""
    return (
        asm("OP_TOALTSTACK OP_DUP") + _slice(8, 1) + _unsigned() + asm("OP_2 OP_4 OP_WITHIN OP_VERIFY")
        + _split(8) + asm("OP_SWAP") + push(amount(TOKEN_SATS) + compact(TOKEN_SIZE) + PREFIX)
        + asm("OP_SWAP OP_CAT") + push(AFTER_QUANTITY) + asm("OP_CAT OP_FROMALTSTACK OP_CAT")
        + push(AFTER_POLICY) + asm("OP_CAT OP_SWAP OP_CAT") + push(SUFFIX) + asm("OP_CAT")
    )


def _two_conserving_outputs():
    """Consume two encoded payouts, compare their sum and serialize both TxOuts."""
    return (
        _split(41) + asm("OP_2DUP") + _slice(0, 8) + _positive_quantity()
        + asm("OP_SWAP") + _slice(0, 8) + _positive_quantity() + asm("OP_ADD OP_FROMALTSTACK OP_NUMEQUALVERIFY")
        + _pick(2) + _build_output() + asm("OP_SWAP") + _pick(2) + _build_output() + asm("OP_SWAP OP_CAT")
    )


def flexible_settlement_lock(root_txid):
    """Open one or two real parents and bind every output to their total.

    vin zero is the funded preparation. An unused disclosure pair is two empty
    pushes. There is no corresponding dummy UTXO or output in the transaction.
    """
    if len(root_txid) != 32:
        raise ValueError("expected wire root txid")
    parent = _parent_quantity(root_txid, flexible=True)
    one_parent = _pick(2) + _pick(2) + _pick(2) + _slice(36, 36) + _pick(9) + parent
    second_parent = _pick(4) + _pick(4) + _pick(2) + _slice(72, 36) + _pick(9) + parent
    one_output = asm("OP_DUP") + _slice(0, 8) + _positive_quantity() + asm("OP_FROMALTSTACK OP_NUMEQUALVERIFY OP_OVER") + _build_output()
    return (
        asm("OP_DEPTH OP_8 OP_NUMEQUALVERIFY") + _current_prevouts(2, other_count=3)
        + asm("OP_OVER") + _slice(0, 36) + asm("OP_OVER") + _slice(68, 36) + asm("OP_EQUALVERIFY")
        + _slice(152, 32) + asm("OP_TOALTSTACK")
        # [D, states, prepB, parentB, prepA, parentA, prevouts]
        + one_parent + asm("OP_TOALTSTACK OP_SIZE 108 OP_NUMEQUAL OP_IF")
        + second_parent + asm("OP_FROMALTSTACK OP_ADD OP_TOALTSTACK OP_ELSE")
        + _pick(3) + push(b"") + asm("OP_EQUALVERIFY") + _pick(4) + push(b"") + asm("OP_EQUALVERIFY OP_ENDIF")
        + asm("OP_2DROP OP_2DROP OP_DROP OP_SIZE 41 OP_NUMEQUAL OP_IF") + one_output
        + asm("OP_ELSE OP_SIZE 82 OP_NUMEQUALVERIFY") + _two_conserving_outputs()
        + asm("OP_ENDIF OP_HASH256 OP_FROMALTSTACK OP_EQUALVERIFY OP_DROP OP_1") + compact_verifier_binding()
    )


def settlement_lock(root_txid):
    if len(root_txid) != 32:
        raise ValueError("expected wire root txid")
    return (
        asm("OP_DEPTH OP_8 OP_NUMEQUALVERIFY") + _current_prevouts()
        + asm("OP_OVER") + _slice(0, 36) + asm("OP_OVER") + _slice(68, 36) + asm("OP_EQUALVERIFY")
        + _slice(152, 32) + asm("OP_TOALTSTACK")
        # The base stack is [D, states, prepB, parentB, prepA, parentA, outpoints].
        + _pick(2) + _pick(2) + _pick(2) + _slice(36, 36) + _pick(9)
        + _parent_quantity(root_txid) + asm("OP_TOALTSTACK")
        + _pick(4) + _pick(4) + _pick(2) + _slice(72, 36) + _pick(9)
        + _parent_quantity(root_txid) + asm("OP_FROMALTSTACK OP_ADD OP_TOALTSTACK OP_2DROP OP_2DROP OP_DROP")
        + asm("OP_SIZE 82 OP_NUMEQUALVERIFY") + _two_conserving_outputs()
        + asm("OP_HASH256 OP_FROMALTSTACK OP_EQUALVERIFY OP_DROP OP_1")
        + compact_verifier_binding()
    )


def policy_digest(lock):
    return sha256(blob(lock)).digest()


def leaf_statement(root_txid, digest, outpoint, raw_parent, raw_preparation=b"", *, flexible=False):
    """Host reference for the smallest D proof statement. Returns (units, digest)."""
    if len(root_txid) != 32 or len(digest) != 32 or len(outpoint) != 36:
        raise ValueError("incomplete leaf context")
    parent = Transaction.parse(raw_parent)
    if parent.serialize() != raw_parent or hash256(raw_parent) != outpoint[:32]:
        raise ValueError("wrong direct parent transaction")
    selected = int.from_bytes(outpoint[32:], "little")
    if selected >= len(parent.outputs):
        raise ValueError("missing selected token vout")
    units, _ = token_state(parent.outputs[selected], digest)
    if len(parent.inputs) == 1 and len(parent.outputs) == 1:
        source = parent.inputs[0]
        if (raw_preparation or source.txid != root_txid or source.vout >= len(ISSUANCE_AMOUNTS)
                or units != ISSUANCE_AMOUNTS[source.vout]):
            raise ValueError("unauthorized issuance slot")
    elif ((len(parent.inputs), len(parent.outputs)) == (3, 2) or
          (flexible and len(parent.inputs) in (2, 3) and len(parent.outputs) in (1, 2))):
        previous = parent.inputs[0]
        if previous.vout != 0 or previous.txid != hash256(raw_preparation):
            raise ValueError("wrong actual prior preparation outpoint")
        prep = Transaction.parse(raw_preparation)
        if (prep.serialize() != raw_preparation or len(prep.inputs) != 1 or len(prep.outputs) != 1
                or policy_digest(prep.outputs[0].script) != digest):
            raise ValueError("wrong prior preparation policy")
    else:
        raise ValueError("unsupported direct parent layout")
    statement = LEAF_DOMAIN + root_txid + digest + outpoint + units.to_bytes(8, "little")
    return units, hash256(statement)


def disclose_transaction(raw, *, reconstruct=False):
    literal = push(raw)
    if not reconstruct or not raw:
        return literal
    return min(literal, reconstruction_script(raw), key=len)


def guard_material(tx, setup, digest, token_parents, *, reconstruct=False, flexible=False):
    """Create public material for two (parent, vout, optional prior prep) tuples."""
    states = b"".join(units.to_bytes(8, "little") + owner for units, owner in (
        token_state(output, digest) for output in tx.outputs))
    material = [push(digest), push(states)]
    if flexible and len(token_parents) == 1:
        material.extend((push(b""), push(b"")))
    for parent, _, prep in reversed(token_parents):
        raw_preparation = prep.serialize() if prep is not None else b""
        material.extend((disclose_transaction(raw_preparation, reconstruct=reconstruct),
                         disclose_transaction(parent.serialize(), reconstruct=reconstruct)))
    material.extend((push(_prevouts(tx)), push(preimage_all(tx, 0, setup.outputs[0].value, COMPACT_SCRIPTCODE))))
    return b"".join(material)
