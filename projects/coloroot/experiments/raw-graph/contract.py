"""Compile and recognize the ColorRoot v1 token lock."""

from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from pathlib import Path

from fourthgraph.bsv.pushtx import fixed_key_checksig
from fourthgraph.bsv.script import asm, is_compressed_public_key, push
from fourthgraph.bsv.transaction import Outpoint, Output
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import SourceCompiler
from fourthgraph.compiler.wordsets import script_word
from fourthgraph.workflow.protocol import FLAG


SOURCE = Path(__file__).with_name("transfer.fth")
NETWORK = "bsv-regtest"
RULE_VERSION = 1
TAG = b"CR" + bytes([RULE_VERSION])
MAX_UNITS = SUPPLY = 10_000
CARRIER_SATS = 1_000
STATE_SIZE = 74
SEPARATOR = asm("OP_CODESEPARATOR")


def native_context_required(_):
    raise ValueError("ForkID binding requires an executing input")


@cache
def script_code():
    vocabulary = {
        "unsigned-le": script_word(
            "bytes", "cell", push(b"\x00") + asm("OP_CAT OP_BIN2NUM"),
            lambda value: int.from_bytes(value, "little"),
        ),
        "le16": script_word(
            "cell", "bytes", asm("OP_2 OP_NUM2BIN"),
            lambda value: value.to_bytes(2, "little", signed=True),
        ),
        "bind-forkid-all": script_word(
            "bytes", "cell", asm("OP_HASH256") + fixed_key_checksig(FLAG, compact=True),
            native_context_required, may_fail=True,
        ),
    }
    compiler = SourceCompiler(SOURCE.read_text(), vocabulary=vocabulary, source_path=SOURCE)
    lock = compile_word(compiler.words["transfer"], "safe", check_input_ranges=False).script
    code = asm("OP_DEPTH OP_6 OP_NUMEQUALVERIFY") + lock
    if not 253 <= len(code) + STATE_SIZE + 2 < 32_768:
        raise ValueError("compiled lock is outside the v1 CompactSize profile")
    return code


def artifact_digest():
    return sha256(script_code()).hexdigest()


@dataclass(frozen=True)
class Token:
    anchor: Outpoint
    units: int
    owner: bytes

    def output(self):
        if not 1 <= self.units <= MAX_UNITS or not is_compressed_public_key(self.owner):
            raise ValueError("invalid token units or compressed owner key")
        state = (TAG + self.anchor.txid + self.anchor.vout.to_bytes(4, "little")
                 + self.units.to_bytes(2, "little") + self.owner)
        return Output(CARRIER_SATS, push(state) + SEPARATOR + script_code())

    @classmethod
    def read(cls, output):
        if not output.script.startswith(bytes([STATE_SIZE]) + TAG[:2]):
            return None
        state = output.script[1:1 + STATE_SIZE]
        if len(state) != STATE_SIZE:
            raise ValueError("malformed ColorRoot state")
        token = cls(Outpoint(state[3:35], int.from_bytes(state[35:39], "little")),
                    int.from_bytes(state[39:41], "little"), state[41:])
        if token.output() != output:
            raise ValueError("noncanonical ColorRoot lock, version or carrier")
        return token
