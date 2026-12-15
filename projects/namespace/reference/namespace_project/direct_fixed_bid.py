"""Construct an experimental direct-pay BID from actual transaction bytes.

This is a Python construction seam, not a published contract ABI. Its fixed
absolute settlement gate does not enforce a post-confirmation bidding window.
The caller must authenticate chain, source lineage and unspentness separately.
"""

from dataclasses import dataclass
from hashlib import sha256
from struct import pack

from ._origin import load_fourthgraph
from .direct_fixed_source import MAX_QUOTE, MAX_ROWS, RESERVE, DirectFixedSource

tx = load_fourthgraph("fourthgraph.bsv.transaction")
script = load_fourthgraph("fourthgraph.bsv.script")
payments = load_fourthgraph("fourthgraph.bsv.native_payments")
artifacts = load_fourthgraph("fourthgraph.bsv.artifacts")

ROW_BYTES = 28
SIGHASH = 0x41


def _decode_table(raw):
    if type(raw) is not bytes or len(raw) % ROW_BYTES or len(raw) > MAX_ROWS * ROW_BYTES:
        raise ValueError("expected a bounded canonical weight table")
    rows = []
    last = -1
    total = 0
    for start in range(0, len(raw), ROW_BYTES):
        key, weight = raw[start:start + 20], int.from_bytes(raw[start + 20:start + ROW_BYTES], "little")
        number = int.from_bytes(key, "little")
        if number <= last or not 0 < weight <= MAX_QUOTE:
            raise ValueError("invalid or unsorted participant weight")
        rows.append((key, weight))
        total += weight
        last = number
    if total > 17 * MAX_QUOTE:
        raise ValueError("participant weights exceed the direct policy bound")
    return tuple(rows), total


def _encode_table(rows):
    return b"".join(key + weight.to_bytes(8, "little") for key, weight in rows)


def _pair_state(parent, policy):
    if type(policy) is not DirectFixedSource or len(parent.outputs) < 2:
        raise ValueError("expected a compiled policy and actual pair transaction")
    states = []
    for role, amount in ((0, RESERVE - 1), (1, 1)):
        output = parent.outputs[role]
        lock = output.script
        if (output.value != amount or len(lock) != 140 + len(policy.auction_code)
                or lock[:2] != bytes((0x4c, 137)) or lock[2] != role
                or lock[139:] != b"\xab" + policy.auction_code):
            raise ValueError("actual predecessor output does not match the approved direct pair")
        states.append(lock[2:139])
    if states[0][1:] != states[1][1:]:
        raise ValueError("actual predecessor pair has different states")
    state = states[0]
    quote = int.from_bytes(state[85:93], "little")
    gate = int.from_bytes(state[93:97], "little")
    if not policy.price_floor <= quote <= MAX_QUOTE or not 1 < gate < 500_000_000:
        raise ValueError("predecessor quote or gate does not match policy")
    return state, quote, gate


def _read_pair(parent, policy, table):
    state, quote, _ = _pair_state(parent, policy)
    rows, total = _decode_table(table)
    if (len(rows) > policy.max_rows or (state[33:53], quote) not in rows
            or state[97:137] != sha256(table).digest() + total.to_bytes(8, "little")):
        raise ValueError("predecessor quote or participant commitment does not match")
    return state, quote, rows, total


@dataclass(frozen=True)
class PreparedBid:
    """Frozen ordered transaction and exact covenant/funding signing material."""
    transaction: object
    covenant_script_sigs: tuple[bytes, bytes]
    funding_digest: bytes
    successor_table: bytes
    fee_sats: int


def distribution(policy, amounts):
    """One output order for OPEN, incremental BID and fixed-price sale."""
    locks = policy.prefix_locks
    if locks and (len(locks) != 4 or len(amounts) != 5 or list(amounts) != [200]*5):
        raise ValueError("isolated prefix pair requires five 200 sat allocations")
    return [tx.Output(value, locks[i-1] if locks and i else payments.p2pkh_lock(policy.prefix_payees[i]))
            for i, value in enumerate(amounts) if value]


def prepare_bid(policy, previous_raw, funding_raw, funding_vout, table, *, bidder, zone, quote,
                prefix_payees, min_fee_sats, max_fee_sats):
    """Construct one unsigned BID from actual predecessor and funding bytes.

    Caller independently checks provenance, spendability, recipient eligibility,
    fee rate and approval. The funding digest is for an external wallet signer.
    Values in excess of the specified outputs are miner fees; there is no change.
    """
    if (type(previous_raw) is not bytes or type(funding_raw) is not bytes
            or not 0 < len(previous_raw) <= 2_000_000 or not 0 < len(funding_raw) <= 2_000_000):
        raise ValueError("bounded actual previous and funding transaction bytes are required")
    if type(bidder) is not bytes or len(bidder) != 20 or type(zone) is not bytes or len(zone) != 32:
        raise ValueError("expected bidder HASH160 and 32-byte Zone root")
    if type(prefix_payees) not in (list, tuple) or len(prefix_payees) != 6:
        raise ValueError("expected the six profile payees")
    if any(type(p) is not bytes or len(p) != 20 or not any(p) for p in prefix_payees):
        raise ValueError("expected nonzero 20-byte payees")
    if type(policy) is not DirectFixedSource or tuple(prefix_payees) != policy.prefix_payees:
        raise ValueError("prefix payees differ from the compiled policy")
    previous, funding = tx.Transaction.parse(previous_raw), tx.Transaction.parse(funding_raw)
    if type(funding_vout) is not int or not 0 <= funding_vout < len(funding.outputs):
        raise ValueError("invalid funding output index")
    # Execution-dependent CODESEPARATOR scriptCode selection is not inferred.
    if any(row["op"] == "OP_CODESEPARATOR" for row in artifacts.script_listing(funding.outputs[funding_vout].script)):
        raise ValueError("funding Script with OP_CODESEPARATOR requires an explicit signing path")
    if previous.txid_wire() == funding.txid_wire() and funding_vout in (0, 1):
        raise ValueError("funding cannot repeat a protocol input")
    state, old_quote, rows, total = _read_pair(previous, policy, table)
    if type(quote) is not int or not old_quote + (old_quote + 15) // 16 <= quote <= MAX_QUOTE:
        raise ValueError("new quote must increase by at least 1/16")
    fee = funding.outputs[funding_vout].value - quote
    if (type(min_fee_sats) is not int or type(max_fee_sats) is not int
            or not 0 < min_fee_sats <= fee <= max_fee_sats):
        raise ValueError("actual no-change funding fee is outside the approved range")

    keys = [int.from_bytes(key, "little") for key, _ in rows]
    key_number = int.from_bytes(bidder, "little")
    position = next((i for i, item in enumerate(keys) if item >= key_number), len(rows))
    if position < len(rows) and rows[position][0] == bidder:
        following = rows[:position] + ((bidder, quote),) + rows[position + 1:]
    else:
        if len(rows) >= policy.max_rows:
            raise ValueError("participant table capacity exceeded")
        following = rows[:position] + ((bidder, quote),) + rows[position:]
    new_table = _encode_table(following)
    _, new_total = _decode_table(new_table)
    descriptor = sha256(new_table).digest() + new_total.to_bytes(8, "little")
    common = state[1:33] + bidder + zone + pack("<Q", quote) + state[93:97] + descriptor
    outputs = [
        tx.Output(RESERVE - 1, script.push(b"\x00" + common) + b"\xab" + policy.auction_code),
        tx.Output(1, script.push(b"\x01" + common) + b"\xab" + policy.auction_code),
        tx.Output(old_quote, payments.p2pkh_lock(state[33:53])),
    ]
    spread = quote - old_quote
    prefix_amounts = [(quote // 64 + int(quote % 64 > i))
                      - (old_quote // 64 + int(old_quote % 64 > i)) for i in range(5 if policy.prefix_locks else 6)]
    outputs.extend(distribution(policy, prefix_amounts))
    reward = spread - sum(prefix_amounts)
    participant_outputs = []
    prefix = 0
    for key, weight in rows:
        amount = reward * (prefix + weight) // total - reward * prefix // total
        prefix += weight
        if amount:
            participant_outputs.append(tx.Output(amount, payments.p2pkh_lock(key)))
    outputs.extend(participant_outputs)
    candidate = tx.Transaction(
        (tx.Input(previous.txid_wire(), 0), tx.Input(previous.txid_wire(), 1),
         tx.Input(funding.txid_wire(), funding_vout)), tuple(outputs),
    )
    if sum(o.value for o in outputs) != RESERVE + quote:
        raise ValueError("BID output accounting is inconsistent")
    base = bidder + zone + pack("<Q", quote) + descriptor
    payloads = (base + pack("<H", position * ROW_BYTES) + table,
                base + b"".join(o.serialize() for o in participant_outputs))
    sponsor = candidate.inputs[2].outpoint()
    witnesses = tuple(
        script.push(sponsor) + script.push(payload)
        + script.push(tx.preimage_forkid(candidate, i, previous.outputs[i].value, policy.auction_code, SIGHASH))
        for i, payload in enumerate(payloads)
    )
    funding_digest = tx.hash256(tx.preimage_forkid(candidate, 2, funding.outputs[funding_vout].value,
                                                    funding.outputs[funding_vout].script, SIGHASH))
    return PreparedBid(candidate, witnesses, funding_digest, new_table, fee)
