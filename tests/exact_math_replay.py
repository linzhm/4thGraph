"""Pinned, offline Script replay helpers for the bounded exact math tests."""
from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm, encode_num, push
from fourthgraph.bsv.transaction import Input, Output, Transaction


def has_chain_gang():
    try:
        from tx_engine import Tx  # noqa: F401
        return chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


def replay(script, values, *, raw_pushes=None):
    from fourthgraph.bsv.chain_gang import validate_at_heights
    from fourthgraph.bsv.differential import is_chain_gang_script_rejection

    parent = Transaction((Input(b'\x78' * 32, 0),), (Output(10000, script),))
    unlocking = (b''.join(push(encode_num(n)) for n in values)
                 if raw_pushes is None else raw_pushes)
    spend = Transaction((Input(parent.txid_wire(), 0, unlocking),),
                        (Output(9000, asm('OP_1')),))
    try:
        validate_at_heights(spend, (parent,), spend_height=4,
                            activation_height=2, utxo_heights=(3,))
    except ValueError as error:
        if not is_chain_gang_script_rejection(error):
            raise
        return False
    return True
