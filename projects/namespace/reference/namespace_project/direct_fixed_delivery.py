"""Construct direct-pay OPEN and SETTLE under the fixed-height research policy."""

from dataclasses import dataclass
from hashlib import sha256
from struct import pack

from .direct_fixed_bid import GATED_PARENT_BYTES, SIGHASH, _pair_state, artifacts, payments, script, tx
from .direct_fixed_source import DirectFixedSource, FREE_STATE, RESERVE, SETTLEMENT_SEQUENCE, TERM_FIXTURE

MAX_RAW_BYTES = 2_000_000
GATED_OPEN_PARENT_BYTES = GATED_PARENT_BYTES


def free_output(policy):
    """Return the exact output that a Path allocation can commit to."""
    if type(policy) is not DirectFixedSource:
        raise ValueError("expected an approved compiled direct policy")
    return tx.Output(RESERVE, script.push(FREE_STATE) + b"\xab" + policy.auction_code)


def _lease_output(policy, delivery):
    state = b"\x03" + delivery + pack("<I", TERM_FIXTURE) + bytes(8)
    state += tx.hash256(free_output(policy).serialize())
    return tx.Output(RESERVE, script.push(state) + b"\xab" + policy.lease_code)


@dataclass(frozen=True)
class PreparedSpend:
    transaction: tx.Transaction
    covenant_script_sigs: tuple[bytes, ...]
    funding_digest: bytes
    fee_sats: int
    funding: tx.Transaction

    def assemble(self, signer):
        """Assemble the fixed candidate with an external funding signer."""
        if not callable(signer):
            raise ValueError("external funding signer is required")
        funding_index = len(self.covenant_script_sigs)
        funding_witness = signer(self.funding, self.transaction, funding_index, self.funding_digest)
        if type(funding_witness) is not bytes or not funding_witness:
            raise ValueError("external signer must return a nonempty scriptSig")
        result = self.transaction
        for index, witness in enumerate(self.covenant_script_sigs):
            result = result.with_script(index, witness)
        return result.with_script(funding_index, funding_witness)


@dataclass(frozen=True)
class PreparedOpen(PreparedSpend):
    opening_table: bytes


def _funding_output(funding, funding_vout):
    if type(funding_vout) is not int or not 0 <= funding_vout < len(funding.outputs):
        raise ValueError("invalid funding output index")
    sponsor = funding.outputs[funding_vout]
    if sponsor.value > tx.MAX_MONEY - RESERVE:
        raise ValueError("the selected inputs exceed the money range")
    return sponsor


def _previous_transactions(previous_raw, funding_raw, funding_vout, *, previous_limit=MAX_RAW_BYTES):
    if (type(previous_raw) is not bytes or not 0 < len(previous_raw) <= previous_limit
            or type(funding_raw) is not bytes or not 0 < len(funding_raw) <= MAX_RAW_BYTES):
        raise ValueError("bounded actual previous and funding transaction bytes are required")
    previous, funding = tx.Transaction.parse(previous_raw), tx.Transaction.parse(funding_raw)
    return previous, funding, _funding_output(funding, funding_vout)


def _fee(value, min_fee_sats, max_fee_sats):
    if (type(min_fee_sats) is not int or type(max_fee_sats) is not int
            or not 0 < min_fee_sats <= value <= max_fee_sats):
        raise ValueError("actual no-change funding fee is outside the approved range")
    return value


def _prepare(policy, candidate, previous, funding, sponsor, payloads, fee_sats):
    if any(row["op"] == "OP_CODESEPARATOR" for row in artifacts.script_listing(sponsor.script)):
        raise ValueError("funding Script with OP_CODESEPARATOR requires an explicit signing path")
    funding_index = len(payloads)
    funding_outpoint = candidate.inputs[funding_index].outpoint()
    witnesses = tuple(
        script.push(funding_outpoint) + script.push(payload)
        + script.push(tx.preimage_forkid(candidate, index, previous.outputs[item.vout].value,
                                         policy.auction_code, SIGHASH))
        for index, (item, payload) in enumerate(zip(candidate.inputs[:funding_index], payloads, strict=True))
    )
    digest = tx.hash256(tx.preimage_forkid(candidate, funding_index, sponsor.value, sponsor.script, SIGHASH))
    return candidate, witnesses, digest, fee_sats, funding


def prepare_open(policy, free_raw, free_vout, funding_raw, funding_vout, *, bidder, zone,
                 gate_height, min_fee_sats, max_fee_sats, gated_v8=False):
    """Prepare fixed-floor OPEN with an absolute gate and exact no-change outputs.

    Caller approves the policy, actual namespace lineage, spendability,
    payee eligibility and fee. The gate is an absolute height.
    """
    if type(gated_v8) is not bool:
        raise ValueError("expected boolean gated V8 comparison flag")
    free = free_output(policy)
    if type(bidder) is not bytes or len(bidder) != 20 or type(zone) is not bytes or len(zone) != 32:
        raise ValueError("expected bidder HASH160 and 32-byte Zone root")
    if type(gate_height) is not int or not 1 < gate_height < 500_000_000:
        raise ValueError("expected an absolute block-height gate")
    if type(free_vout) is not int or free_vout != 0:
        raise ValueError("this compiled Free policy requires output index zero")
    previous, funding, sponsor = _previous_transactions(
        free_raw, funding_raw, funding_vout,
        previous_limit=GATED_OPEN_PARENT_BYTES if gated_v8 else MAX_RAW_BYTES)
    if not previous.outputs or previous.outputs[0] != free:
        raise ValueError("actual Free output differs from approved policy")
    protocol_input = tx.Input(previous.txid_wire(), free_vout)
    funding_input = tx.Input(funding.txid_wire(), funding_vout)
    if protocol_input.outpoint() == funding_input.outpoint():
        raise ValueError("funding cannot repeat the Free input")
    fee = _fee(sponsor.value - policy.price_floor, min_fee_sats, max_fee_sats)

    gate = pack("<I", gate_height)
    quote = pack("<Q", policy.price_floor)
    table = bidder + quote
    descriptor = sha256(table).digest() + quote
    payload = bidder + zone + quote + gate + descriptor
    round_id = sha256(policy.domain + protocol_input.outpoint() + gate).digest()
    outputs = [tx.Output(amount, script.push(bytes((role,)) + round_id + payload) + b"\xab" + policy.auction_code)
               for role, amount in ((0, RESERVE - 1), (1, 1))]
    shares = [policy.price_floor // 64 + int(policy.price_floor % 64 > i) for i in range(6)]
    outputs.extend(tx.Output(amount, payments.p2pkh_lock(payee))
                   for payee, amount in zip(policy.prefix_payees, shares, strict=True) if amount)
    remainder = policy.price_floor - sum(shares)
    if remainder:
        outputs.append(tx.Output(remainder, payments.p2pkh_lock(policy.prefix_payees[0])))
    candidate = tx.Transaction((protocol_input, funding_input), tuple(outputs))
    return PreparedOpen(*_prepare(policy, candidate, previous, funding, sponsor, (payload,), fee), table)


def prepare_settle(policy, previous_raw, funding_raw, funding_vout, *, min_fee_sats, max_fee_sats, gated_v8=False):
    """Prepare delivery of a single Lease from the actual pair's round, leader and Zone.

    The selected chain view must independently establish ancestry, maturity
    and unspentness. A participant table is needed for BID, not delivery.
    The nonfinal protocol sequences activate the pair's absolute height lock.
    """
    if type(gated_v8) is not bool:
        raise ValueError("expected boolean gated V8 comparison flag")
    previous, funding, sponsor = _previous_transactions(
        previous_raw, funding_raw, funding_vout,
        previous_limit=GATED_PARENT_BYTES if gated_v8 else MAX_RAW_BYTES)
    state, _, gate_height = _pair_state(previous, policy)
    previous_id = previous.txid_wire()
    funding_id = funding.txid_wire()
    if funding_id == previous_id and funding_vout in (0, 1):
        raise ValueError("funding cannot repeat a protocol input")
    fee = _fee(sponsor.value, min_fee_sats, max_fee_sats)

    candidate = tx.Transaction(
        (tx.Input(previous_id, 0, sequence=SETTLEMENT_SEQUENCE),
         tx.Input(previous_id, 1, sequence=SETTLEMENT_SEQUENCE),
         tx.Input(funding_id, funding_vout)),
        (_lease_output(policy, state[1:85]),), locktime=gate_height - 1,
    )
    return PreparedSpend(*_prepare(policy, candidate, previous, funding, sponsor, (b"", b""), fee))
