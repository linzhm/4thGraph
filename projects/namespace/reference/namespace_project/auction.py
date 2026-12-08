"""Fixed-slot namespace auction construction. No fixture keys or local signer."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from ._origin import load_fourthgraph

tx = load_fourthgraph("fourthgraph.bsv.transaction")
payments = load_fourthgraph("fourthgraph.bsv.native_payments")
script = load_fourthgraph("fourthgraph.bsv.script")
ScriptBuilder = load_fourthgraph("fourthgraph.compiler.script.builder").ScriptBuilder

PROJECT = Path(__file__).resolve().parents[2]
SOURCE = PROJECT / "forth" / "paired.fth"
LEASE_SOURCE = PROJECT / "forth" / "paired-lease.fth"
SIGHASH = 0x41
NONFINAL = 0xFFFFFFFE

@dataclass(frozen=True)
class PairState:
    round_id: bytes
    leader: bytes
    zone: bytes
    price: int

    def __post_init__(self):
        if len(self.round_id) != 32 or len(self.leader) != 20 or len(self.zone) != 32:
            raise ValueError("expected round and Zone digests and 20-byte leader hash")
        if type(self.price) is not int or not 0 < self.price <= 2_100_000_000_000_000:
            raise ValueError("invalid auction price")

    def next_fields(self):
        return self.leader + self.zone + self.price.to_bytes(8, "little")

    def locking_fields(self, role):
        return bytes([role]) + self.round_id + self.next_fields()


@dataclass(frozen=True)
class PairTemplate:
    tx: object
    payments: object
    script: object
    code: bytes
    close_height: int
    expiry_height: int
    credential_amount: int
    lease_amount: int
    payout_hash: bytes
    lease_code: bytes | None = None

    def pair_outputs(self, state):
        def lock(role):
            return self.script.push(state.locking_fields(role)) + b"\xab" + self.code

        return self.tx.Output(self.credential_amount, lock(0)), self.tx.Output(state.price, lock(1))

    def bid(self, previous, funding, old_state, next_state, *, funding_vout=0):
        if next_state.round_id != old_state.round_id:
            raise ValueError("BID must remain in the same round")
        return self.tx.Transaction(
            (self.tx.Input(previous.txid_wire(), 0), self.tx.Input(previous.txid_wire(), 1),
             self.tx.Input(funding.txid_wire(), funding_vout)),
            self.pair_outputs(next_state) + (
                self.tx.Output(old_state.price, self.payments.p2pkh_lock(old_state.leader)),
            ),
        )

    def settlement(self, previous, state):
        expiry = self.expiry_height.to_bytes(4, "little")
        payout = self.tx.Output(state.price, self.payments.p2pkh_lock(self.payout_hash))
        if self.lease_code is None:
            metadata = b"YNSP\x01" + state.round_id + state.zone + expiry
            delivered = self.tx.Output(self.lease_amount, self.payments.p2pkh_lock(state.leader))
            outputs = (delivered, payout, self.tx.Output(0, b"\x00\x6a" + self.script.push(metadata)))
        else:
            lock = self.script.push(state.round_id + state.leader + state.zone + expiry) + b"\xab" + self.lease_code
            outputs = (self.tx.Output(self.lease_amount, lock), payout)
        return self.tx.Transaction(
            tuple(self.tx.Input(previous.txid_wire(), role, sequence=NONFINAL) for role in (0, 1)),
            outputs,
            locktime=self.close_height,
        )



def compile_pair(*, payout_hash, close_height=110, expiry_height=210,
                 credential_amount=20_000, lease_amount=19_000, lease_code=None):
    if len(payout_hash) != 20 or not 0 < close_height < expiry_height < 500_000_000:
        raise ValueError("expected payout HASH160 and increasing fixture heights")
    if not 0 < lease_amount < credential_amount <= tx.MAX_MONEY:
        raise ValueError("credential must cover the lease output and settlement fee")
    bindings = {
        "close-height": close_height.to_bytes(4, "little"),
        "expiry-height": expiry_height.to_bytes(4, "little"),
        "credential-amount": credential_amount.to_bytes(8, "little"),
        "lease-amount": lease_amount.to_bytes(8, "little"),
        "payout-hash": payout_hash,
    }
    source, entry = SOURCE, "paired"
    if lease_code is not None:
        if not isinstance(lease_code, bytes) or not lease_code:
            raise ValueError("invalid Lease code")
        bindings["lease-code-hash"] = sha256(lease_code).digest()
        source, entry = LEASE_SOURCE, "paired-lease"
    code = ScriptBuilder.from_file(source, bindings=bindings).emit(entry, b"")
    return PairTemplate(tx, payments, script, code, close_height, expiry_height,
                        credential_amount, lease_amount, payout_hash, lease_code)
