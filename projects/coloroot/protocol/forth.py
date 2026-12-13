"""Supply the native operations used by Coloroot's Forth covenants."""

from pathlib import Path

from fourthgraph.bsv.pushtx import fixed_key_checksig
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import FORKID, SIGHASH_ALL
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import SourceCompiler
from fourthgraph.compiler.wordsets import Primitive, script_word


def _script_num16(value):
    magnitude = abs(value)
    if magnitude >= 1 << 15:
        raise ValueError("ScriptNum does not fit in two bytes")
    signed_magnitude = magnitude | (0x8000 if value < 0 else 0)
    return signed_magnitude.to_bytes(2, "little")


def _require_executing_input(*_):
    raise ValueError("ForkID binding requires an executing input")


_VOCABULARY = {
    "unsigned-le>cell": script_word("bytes", "cell", push(b"\x00") + asm("OP_CAT OP_BIN2NUM"),
                                    lambda data: int.from_bytes(data, "little"), may_fail=True),
    "cell>script-num16": script_word("cell", "bytes", asm("OP_2 OP_NUM2BIN"), _script_num16, may_fail=True),
    "bind-forkid-all": Primitive(("bytes",), ("cell",),
                                asm("OP_HASH256") + fixed_key_checksig(FORKID | SIGHASH_ALL, compact=True),
                                _require_executing_input, "native ForkID ALL CHECKSIG", may_fail=True,
                                requires_checksig=True),
}


def compile_settlement(source: Path, *, optimize: str = "safe") -> bytes:
    """Lower a Coloroot settlement entry using the 4thGraph source compiler."""
    compiler = SourceCompiler(source.read_text(encoding="utf-8"), source_path=source, vocabulary=_VOCABULARY)
    return compile_word(compiler.words["settle"], optimize, spend_entry=True).script
