"""Executable relation reference. All colored locks are deliberately unspendable."""

from dataclasses import dataclass

from fourthgraph.bsv.transaction import (
    Outpoint, Output, Transaction, amount, compact, hash256, preimage_all,
)


FRAME = b"coloroot/settlement-lineage/reference/v1\0"
COLOR_PREFIX = b"\x00\x6a\x20"
FIELDS_SIZE = 104
PROFILE_SIZE = 32
INPUT_BATCH_SIZE = 6


@dataclass(frozen=True)
class Profile:
    anchor: bytes
    issued_units: int

    def __post_init__(self):
        if len(self.anchor) != 36 or self.issued_units <= 0:
            raise ValueError("expected an exact issuance anchor and positive supply")
        amount(self.issued_units)

    @property
    def identifier(self):
        return hash256(b"coloroot/reference-profile/v1\0" + self.anchor + amount(self.issued_units))


def colored_output(profile, units, holder):
    if not isinstance(holder, bytes) or len(holder) != 20 or type(units) is not int or units <= 0:
        raise ValueError("expected positive units and a 20-byte synthetic holder identifier")
    return Output(units, COLOR_PREFIX + profile.identifier + b"\x14" + holder)


def holder_of(output, profile):
    prefix = COLOR_PREFIX + profile.identifier + b"\x14"
    if output.script.startswith(prefix) and len(output.script) == len(prefix) + 20 and output.value > 0:
        return output.script[len(prefix):]
    return None


def is_p2pkh(script):
    return len(script) == 25 and script.startswith(b"\x76\xa9\x14") and script.endswith(b"\x88\xac")


def transaction_fields(tx):
    """The SIGHASH_ALL | FORKID fields shared by the inputs of a transaction."""
    return (
        tx.version.to_bytes(4, "little")
        + hash256(b"".join(txin.outpoint() for txin in tx.inputs))
        + hash256(b"".join(txin.sequence.to_bytes(4, "little") for txin in tx.inputs))
        + hash256(b"".join(output.serialize() for output in tx.outputs))
        + tx.locktime.to_bytes(4, "little")
    )


def input_batches(count):
    return tuple(tuple(range(start, min(start + INPUT_BATCH_SIZE, count)))
                 for start in range(0, count, INPUT_BATCH_SIZE))


@dataclass(frozen=True)
class Transition:
    carrier: int
    frame: bytes
    color_inputs: tuple[int, ...]
    color_outputs: tuple[int, ...]
    sponsor_inputs: tuple[int, ...]
    batches: tuple[tuple[int, ...], ...]
    fee_satoshis: int


class ReferenceHistory:
    """Replay exact raw parents locally, substituting history for a recursive verifier."""

    def __init__(self, profile, supplied_funding=()):
        self.profile = profile
        self.transactions = {}
        self.accepted = {}
        self.consumed = set()
        for raw in supplied_funding:
            tx = Transaction.parse(raw)
            self.transactions[tx.txid_wire()] = tx

    def _derive(self, tx):
        keys = tuple(item.outpoint() for item in tx.inputs)
        if not keys or len(set(keys)) != len(keys) or any(key in self.consumed for key in keys):
            raise ValueError("the reference history requires unused, distinct inputs")
        fields = transaction_fields(tx)
        color = []
        anchor = []
        sponsor = []
        links = []
        input_value = 0
        input_units = 0
        for index, (txin, key) in enumerate(zip(tx.inputs, keys, strict=True)):
            parent = self.transactions.get(txin.txid)
            if parent is None or txin.vout >= len(parent.outputs):
                raise ValueError("the exact parent transaction and output are required")
            previous = parent.outputs[txin.vout]
            input_value += previous.value
            if key == self.profile.anchor:
                anchor.append(index)
                parent_commit = hash256(b"anchor\0" + key + previous.serialize())
            elif holder_of(previous, self.profile) is not None:
                parent_commit = self.accepted.get(txin.txid)
                if parent_commit is None:
                    raise ValueError("colored input lacks an accepted parent statement")
                color.append(index)
                input_units += previous.value
            elif is_p2pkh(previous.script):
                sponsor.append(index)
                continue
            else:
                raise ValueError("input is neither the approved anchor, an accepted colored output, nor P2PKH")
            preimage = preimage_all(tx, index, previous.value, previous.script)
            if preimage[:68] + preimage[-40:-4] != fields:
                raise ValueError("native ForkID fields differ from the transaction view")
            links.append(index.to_bytes(4, "little") + key + parent_commit)

        issuing = bool(anchor)
        if issuing and (len(anchor) != 1 or color):
            raise ValueError("issuance must spend the approved anchor without colored inputs")
        if not issuing and not color:
            raise ValueError("settlement requires a colored input")
        outputs = tuple(i for i, out in enumerate(tx.outputs) if holder_of(out, self.profile) is not None)
        output_units = sum(tx.outputs[i].value for i in outputs)
        if not outputs or output_units != (self.profile.issued_units if issuing else input_units):
            raise ValueError("the colored supply must balance")
        fee = input_value - sum(out.value for out in tx.outputs)
        if fee < 0:
            raise ValueError("satoshi inputs do not cover outputs")
        carrier = (anchor if issuing else color)[0]
        lineage = hash256(b"coloroot/reference-links/v1\0" + compact(len(links)) + b"".join(links))
        frame = FRAME + self.profile.identifier + bytes((issuing,)) + fields + lineage
        return Transition(carrier, frame, tuple(color), outputs, tuple(sponsor), input_batches(len(keys)), fee)

    def prepare(self, tx):
        if any(txin.script for txin in tx.inputs):
            raise ValueError("prepare requires an unsigned reference candidate")
        transition = self._derive(tx)
        return tx.with_script(transition.carrier, transition.frame), transition

    def accept(self, raw, batches):
        """Validate the supplied raw transaction and complete input coverage."""
        tx = Transaction.parse(raw)
        transition = self._derive(tx)
        if batches != transition.batches:
            raise ValueError("input batches must cover every actual input in order")
        if tuple(txin.script for txin in tx.inputs) != tuple(
            transition.frame if index == transition.carrier else b"" for index in range(len(tx.inputs))
        ):
            raise ValueError("expected one matching reference frame in the designated input")
        txid = tx.txid_wire()
        self.transactions[txid] = tx
        self.accepted[txid] = hash256(transition.frame)
        self.consumed.update(txin.outpoint() for txin in tx.inputs)
        return transition


def extract_output(raw, outpoint: Outpoint, profile):
    """Extract a selected vout and shared frame from one original transaction."""
    tx = Transaction.parse(raw)
    if tx.txid_wire() != outpoint.txid or not 0 <= outpoint.vout < len(tx.outputs):
        raise ValueError("the original transaction does not contain the requested outpoint")
    output = tx.outputs[outpoint.vout]
    holder = holder_of(output, profile)
    if holder is None:
        raise ValueError("selected output is not colored under the approved reference profile")
    carriers = [i for i, txin in enumerate(tx.inputs) if txin.script]
    if len(carriers) != 1:
        raise ValueError("expected one reference frame")
    carrier, = carriers
    prefix = FRAME + profile.identifier
    frame = tx.inputs[carrier].script
    field_start = len(prefix) + 1
    if (not frame.startswith(prefix) or len(frame) != field_start + FIELDS_SIZE + 32
            or frame[len(prefix)] not in (0, 1)
            or frame[field_start:field_start + FIELDS_SIZE] != transaction_fields(tx)):
        raise ValueError("reference frame does not match the original transaction fields")
    return {"outpoint": outpoint.text(), "output": output.serialize().hex(), "units": output.value,
            "holder": holder.hex(), "carrier": carrier, "shared_frame_sha256d": hash256(frame).hex(),
            "proof_status": "not_run"}
