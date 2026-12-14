"""Build owner transitions for the compiled fixed-gate direct-pay Lease."""

from dataclasses import dataclass
from hashlib import new, sha256

from .direct_fixed_bid import SIGHASH, artifacts, payments, script, tx
from .direct_fixed_delivery import MAX_RAW_BYTES, _fee, _funding_output, _previous_transactions, free_output
from .direct_fixed_source import RESERVE, DirectFixedSource


OPERATIONS = {"update": 0, "transfer": 1, "renew": 2, "release": 3}
MAX_CREDITS = 100_000_000
RENEWAL_CREDITS = 10
RENEWAL_PRICE = 2_000


@dataclass(frozen=True)
class LeaseState:
    round_id: bytes
    owner: bytes
    zone: bytes
    credits: int


def lease_state(policy, output):
    """Decode the exact approved role-03 Lease output."""
    if type(policy) is not DirectFixedSource or not isinstance(output, tx.Output):
        raise ValueError("expected an approved direct policy and actual Lease output")
    lock = output.script
    if (output.value != RESERVE or lock[:3] != b"\x4c\x81\x03"
            or lock[91:99] != bytes(8) or lock[131:] != b"\xab" + policy.lease_code
            or lock[99:131] != tx.hash256(free_output(policy).serialize())):
        raise ValueError("output does not match the approved direct Lease")
    credits = int.from_bytes(lock[87:91], "little")
    if credits > MAX_CREDITS:
        raise ValueError("Lease credits exceed the compiled bound")
    return LeaseState(lock[3:35], lock[35:55], lock[55:87], credits)


def _candidate(policy, lease_txid, old_output, funding, funding_vout, action, owner, zone, credits):
    old = lease_state(policy, old_output)
    if (type(action) is not str or action not in OPERATIONS
            or type(owner) is not bytes or len(owner) != 20
            or type(zone) is not bytes or len(zone) != 32
            or type(credits) is not int or not 0 <= credits <= MAX_CREDITS):
        raise ValueError("expected an owner operation, HASH160, Zone root and bounded term credits")
    owner_changed, zone_changed = owner != old.owner, zone != old.zone
    if action == "update":
        valid = not owner_changed and zone_changed and credits == old.credits
    elif action == "transfer":
        increment = policy.renewal_credits if policy.transfer_occupancy else 0
        valid = owner_changed and not zone_changed and credits == old.credits + increment
    else:
        increment = policy.renewal_credits if action == "renew" else 0
        valid = not owner_changed and not zone_changed and credits == old.credits + increment
    if not valid:
        raise ValueError("successor fields do not match the selected Lease operation")

    lease_input = tx.Input(lease_txid, 0)
    funding_input = tx.Input(funding.txid_wire(), funding_vout)
    if lease_input.outpoint() == funding_input.outpoint():
        raise ValueError("funding cannot repeat the Lease input")

    fields = owner + zone + credits.to_bytes(4, "little")
    if action == "release":
        outputs = (free_output(policy),)
    else:
        previous_lock = old_output.script
        outputs = (tx.Output(RESERVE, previous_lock[:35] + fields + previous_lock[91:]),)
    if action == "transfer" and policy.transfer_occupancy:
        outputs += tuple(tx.Output(policy.transfer_occupancy // 5, payments.p2pkh_lock(key))
                         for key in policy.prefix_payees[:5])
    if action == "renew":
        outputs += (tx.Output(RENEWAL_PRICE, payments.p2pkh_lock(policy.prefix_payees[0])),)
    fee = _fee(funding.outputs[funding_vout].value - sum(output.value for output in outputs[1:]),
               1, tx.MAX_MONEY)
    return tx.Transaction((lease_input, funding_input), outputs), old, fields, fee


def _candidate_for_transaction(policy, previous, funding, funding_vout, action, owner, zone, credits):
    if not previous.outputs:
        raise ValueError("actual predecessor must have a Lease at output zero")
    return _candidate(policy, previous.txid_wire(), previous.outputs[0],
                      funding, funding_vout, action, owner, zone, credits)


def lease_candidate(policy, previous_raw, funding_raw, funding_vout, *, action, owner, zone, credits):
    """Reconstruct an unsigned successor from the actual Lease and funding prevouts.

    The caller authenticates input lineage, Script execution and the lease
    term in its independently approved chain view.
    """
    previous, funding, _ = _previous_transactions(previous_raw, funding_raw, funding_vout)
    candidate, _, _, _ = _candidate_for_transaction(policy, previous, funding, funding_vout, action, owner, zone, credits)
    return candidate


def lease_candidate_from_prevout(policy, lease_txid, lease_vout, lease_output, funding_raw, funding_vout, *,
                                 action, owner, zone, credits):
    """Reconstruct a successor from an independently authenticated Lease prevout.

    Pass the exact 32-byte wire-order txid and output zero committed by the
    caller's approved proof. The caller authenticates the outpoint-to-output
    binding, funding ancestry, Script execution and Lease term.
    """
    if type(lease_txid) is not bytes or len(lease_txid) != 32 or type(lease_vout) is not int or lease_vout != 0:
        raise ValueError("expected a wire-order Lease transaction ID and output zero")
    if (not isinstance(lease_output, tx.Output) or type(lease_output.value) is not int
            or type(lease_output.script) is not bytes):
        raise ValueError("expected the authenticated Lease output")
    if type(funding_raw) is not bytes or not 0 < len(funding_raw) <= MAX_RAW_BYTES:
        raise ValueError("bounded actual funding transaction bytes are required")
    funding = tx.Transaction.parse(funding_raw)
    _funding_output(funding, funding_vout)
    candidate, _, _, _ = _candidate(policy, lease_txid, lease_output, funding, funding_vout, action, owner, zone, credits)
    return candidate


@dataclass(frozen=True)
class PreparedLease:
    transaction: tx.Transaction
    owner_digest: bytes
    funding_digest: bytes
    fee_sats: int
    _previous: tx.Transaction
    _funding: tx.Transaction
    _intent: bytes
    _owner_preimage: bytes

    def assemble(self, owner_signer, funding_signer):
        """Assemble the unchanged candidate using both external authorization callbacks."""
        if not callable(owner_signer) or not callable(funding_signer):
            raise ValueError("external owner and funding signers are required")
        signature = owner_signer(self._previous, self.transaction, 0, self.owner_digest)
        if (type(signature) is not bytes or not 9 <= len(signature) <= 73
                or signature[:2] != bytes((0x30, len(signature) - 3)) or signature[-1] != SIGHASH):
            raise ValueError("owner signer must return DER signature and ForkID ALL")
        funding_script = funding_signer(self._funding, self.transaction, 1, self.funding_digest)
        if type(funding_script) is not bytes or not funding_script:
            raise ValueError("funding signer must return a nonempty scriptSig")
        sponsor = self.transaction.inputs[1].outpoint()
        witness = script.push(sponsor) + script.push(self._intent + signature) + script.push(self._owner_preimage)
        return self.transaction.with_script(0, witness).with_script(1, funding_script)


def prepare_lease(policy, previous_raw, funding_raw, funding_vout, *, action, owner, zone, credits,
                  owner_public_key, min_fee_sats, max_fee_sats):
    """Freeze the direct Lease candidate and both ForkID ALL signing digests."""
    previous, funding, sponsor = _previous_transactions(previous_raw, funding_raw, funding_vout)
    candidate, old, fields, fee = _candidate_for_transaction(
        policy, previous, funding, funding_vout, action, owner, zone, credits,
    )
    _fee(fee, min_fee_sats, max_fee_sats)
    if (type(owner_public_key) is not bytes or not script.is_compressed_public_key(owner_public_key)
            or new("ripemd160", sha256(owner_public_key).digest()).digest() != old.owner):
        raise ValueError("owner public key must match the actual Lease controller")
    if any(row["op"] == "OP_CODESEPARATOR" for row in artifacts.script_listing(sponsor.script)):
        raise ValueError("funding Script with OP_CODESEPARATOR requires an explicit signing path")

    owner_preimage = tx.preimage_forkid(candidate, 0, previous.outputs[0].value, policy.lease_code, SIGHASH)
    funding_preimage = tx.preimage_forkid(candidate, 1, sponsor.value, sponsor.script, SIGHASH)
    intent = bytes((OPERATIONS[action],)) + fields + owner_public_key
    return PreparedLease(candidate, tx.hash256(owner_preimage), tx.hash256(funding_preimage),
                         fee, previous, funding, intent, owner_preimage)
