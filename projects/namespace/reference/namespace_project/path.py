"""Experimental character Path; callers must authenticate the pinned root and chain."""
from dataclasses import dataclass
from pathlib import Path

from .auction import SIGHASH, ScriptBuilder, script, tx
from ._origin import load_fourthgraph

script_listing = load_fourthgraph("fourthgraph.bsv.artifacts").script_listing
SOURCE = Path(__file__).resolve().parents[2] / "forth" / "namespace-path.fth"
ALPHABET = b"abcdefghijklmnopqrstuvwxyz0123456789-"
EMPTY = bytes(len(ALPHABET))
MAX_LABEL = 63


@dataclass(frozen=True)
class PathState:
    prefix: bytes = b""
    mask: bytes = EMPTY

    def __post_init__(self):
        if (not isinstance(self.prefix, bytes) or not isinstance(self.mask, bytes)
                or len(self.mask) != len(ALPHABET) or any(x not in (0, 1) for x in self.mask)
                or len(self.prefix) > MAX_LABEL or self.prefix.startswith(b"-")
                or any(x not in ALPHABET for x in self.prefix)):
            raise ValueError("invalid Path state")

    def expand(self, char):
        if not isinstance(char, str) or len(char) != 1 or ord(char) not in ALPHABET:
            raise ValueError("expected one canonical ASCII character")
        ordinal = ALPHABET.index(ord(char))
        if (len(self.prefix) == MAX_LABEL or self.mask[ordinal]
                or (char == "-" and len(self.prefix) in (0, MAX_LABEL - 1))):
            raise ValueError("character unavailable or cannot lead to a canonical name")
        parent_mask = self.mask[:ordinal] + b"\x01" + self.mask[ordinal + 1:]
        return ordinal, PathState(self.prefix, parent_mask), PathState(self.prefix + char.encode("ascii"))


@dataclass(frozen=True)
class CharacterPath:
    code: bytes
    free_output: object
    path_amount: int
    minimum: int = 1

    def path(self, state):
        return tx.Output(self.path_amount, script.push(state.mask + state.prefix) + b"\xab" + self.code)

    def state(self, output):
        suffix = b"\xab" + self.code
        if output.value != self.path_amount or not output.script.endswith(suffix):
            raise ValueError("not an approved Path output")
        encoded = output.script[:-len(suffix)]
        header = 2 if encoded[:1] == b"\x4c" else 1
        fields = encoded[header:]
        state = PathState(fields[len(ALPHABET):], fields[:len(ALPHABET)])
        if self.path(state) != output:
            raise ValueError("noncanonical Path state push")
        return state

    def outputs(self, state, char):
        _, parent, child = state.expand(char)
        paths = (self.path(parent), self.path(child))
        return paths if char == "-" or len(child.prefix) < self.minimum else (self.free_output,) + paths

    def candidate(self, parent, vout, sponsor, sponsor_vout, char):
        if not (0 <= vout < len(parent.outputs) and 0 <= sponsor_vout < len(sponsor.outputs)):
            raise ValueError("nonexistent previous output")
        a, b = tx.Input(parent.txid_wire(), vout), tx.Input(sponsor.txid_wire(), sponsor_vout)
        if a.outpoint() == b.outpoint():
            raise ValueError("sponsor must be distinct")
        return tx.Transaction((a, b), self.outputs(self.state(parent.outputs[vout]), char))

    def sign(self, candidate, parent, sponsor, char, signer, *, min_fee, max_fee):
        """Bind an unsigned candidate and call an external funding signer exactly once."""
        candidate, parent, sponsor = (tx.Transaction.parse(x.serialize()) for x in (candidate, parent, sponsor))
        if (len(candidate.inputs) != 2 or any(x.script or x.sequence != 0xffffffff for x in candidate.inputs)
                or candidate.version != 2 or candidate.locktime != 0):
            raise ValueError("expected the complete unsigned Path candidate")
        a, b = candidate.inputs
        if (a.txid != parent.txid_wire() or b.txid != sponsor.txid_wire() or a.outpoint() == b.outpoint()
                or a.vout >= len(parent.outputs) or b.vout >= len(sponsor.outputs)):
            raise ValueError("candidate does not consume both actual distinct prevouts")
        previous, funding = parent.outputs[a.vout], sponsor.outputs[b.vout]
        state = self.state(previous)
        ordinal, _, child = state.expand(char)
        if candidate.outputs != self.outputs(state, char):
            raise ValueError("candidate differs from the approved transition")
        total = previous.value + funding.value
        fee = total - sum(x.value for x in candidate.outputs)
        if (total > tx.MAX_MONEY or type(min_fee) is not int or type(max_fee) is not int
                or not 0 < min_fee <= fee <= max_fee):
            raise ValueError("fee outside approved bounds")
        if any(x["op"] == "OP_CODESEPARATOR" for x in script_listing(funding.script)):
            raise ValueError("funding OP_CODESEPARATOR requires an explicit signing path")
        image = tx.preimage_forkid(candidate, 0, previous.value, self.code, SIGHASH)
        free = b"" if child.prefix.endswith(b"-") or len(child.prefix) < self.minimum else self.free_output.serialize()
        witness = script.push(b.outpoint()) + script.number(ordinal) + script.push(free) + script.push(image)
        funding_image = tx.preimage_forkid(candidate, 1, funding.value, funding.script, SIGHASH)
        funding_sig = signer(sponsor, candidate, 1, tx.hash256(funding_image))
        if not isinstance(funding_sig, bytes) or not funding_sig:
            raise ValueError("external signer must return a nonempty scriptSig")
        return candidate.with_script(0, witness).with_script(1, funding_sig)


def compile_path(free_output, *, path_amount=3000, five=False, named=None):
    """Compile a Path committing to one exact serialized Free output (not its ancestry)."""
    if not isinstance(free_output, tx.Output) or not 0 < free_output.value <= tx.MAX_MONEY:
        raise ValueError("expected a positive native Free output")
    if type(path_amount) is not int or not 0 < path_amount <= tx.MAX_MONEY:
        raise ValueError("invalid Path reserve")
    # Freeze caller input and validate its serialized amount now.
    free_output = tx.Output(free_output.value, bytes(free_output.script))
    bindings = {"close-height": bytes(4), "expiry-height": bytes(4), "lease-amount": bytes(8),
                "payout-hash": bytes(20), "credential-amount": bytes(8),
                "namespace-path-amount": path_amount.to_bytes(8, "little"),
                "namespace-alphabet": ALPHABET, "namespace-empty-mask": EMPTY,
                "namespace-free-hash": tx.hash256(free_output.serialize())}
    if named:
        for terminal in ("money", "moneygod"):
            bindings[terminal+"-free-hash"] = tx.hash256(named[terminal].serialize())
        code = ScriptBuilder.from_file(SOURCE.with_name("named-path-ten.fth"), bindings=bindings).emit("named-path", b"")
        return CharacterPath(code, free_output, path_amount, 5)
    code = ScriptBuilder.from_file(SOURCE.with_name("namespace-five.fth") if five else SOURCE,
                                          bindings=bindings).emit("five-path" if five else "namespace-path", b"")
    return CharacterPath(code, free_output, path_amount, 5 if five else 1)
