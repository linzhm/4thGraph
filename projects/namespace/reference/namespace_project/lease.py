"""Namespace Lease construction and host-side lifecycle rules."""
from dataclasses import dataclass
from pathlib import Path
from ._origin import load_fourthgraph

tx = load_fourthgraph("fourthgraph.bsv.transaction")
payments = load_fourthgraph("fourthgraph.bsv.native_payments")
script = load_fourthgraph("fourthgraph.bsv.script")
ScriptBuilder = load_fourthgraph("fourthgraph.compiler.script.builder").ScriptBuilder

SOURCE = Path(__file__).resolve().parents[2] / "forth" / "lease.fth"
MAX_EXPIRY = 499_999_999
OPERATIONS = {"update": 0, "transfer": 1, "renew": 2}
SIGHASH_ALL = 0x41


@dataclass(frozen=True)
class LeaseState:
    round_id: bytes
    owner: bytes
    zone: bytes
    expiry: int

    def __post_init__(self):
        if len(self.round_id) != 32 or len(self.owner) != 20 or len(self.zone) != 32:
            raise ValueError("invalid Lease round, owner, or record root")
        if type(self.expiry) is not int or not 1 <= self.expiry <= MAX_EXPIRY:
            raise ValueError("invalid Lease expiry height")

    def encode(self):
        return self.round_id + self.owner + self.zone + self.expiry.to_bytes(4, "little")

    @classmethod
    def decode(cls, state):
        if len(state) != 88:
            raise ValueError("expected 88 bytes of Lease state")
        return cls(state[:32], state[32:52], state[52:84], int.from_bytes(state[84:], "little"))


@dataclass(frozen=True)
class LeaseTemplate:
    tx: object
    payments: object
    script: object
    code: bytes
    amount: int
    renewal_price: int
    renewal_period: int
    renewal_recipient: bytes

    def output(self, state):
        return self.tx.Output(self.amount, self.script.push(state.encode()) + b"\xab" + self.code)

    def state(self, output):
        lock = output.script
        if (output.value != self.amount or len(lock) != 91 + len(self.code)
                or lock[:2] != b"\x4c\x58" or lock[90:] != b"\xab" + self.code):
            raise ValueError("output does not match the approved Lease template")
        return LeaseState.decode(lock[2:90])

    def check_transition(self, action, old, new, *, height=None):
        if action not in OPERATIONS or new.round_id != old.round_id:
            raise ValueError("unknown operation or wrong Lease round")
        if height is not None and (type(height) is not int or not 0 <= height < old.expiry):
            raise ValueError("Lease transition did not confirm before expiry")
        owner_changed = old.owner != new.owner
        zone_changed = old.zone != new.zone
        if action == "update":
            valid = not owner_changed and zone_changed and new.expiry == old.expiry
        elif action == "transfer":
            valid = owner_changed and not zone_changed and new.expiry == old.expiry
        else:
            valid = not owner_changed and not zone_changed and new.expiry == old.expiry + self.renewal_period
        if not valid:
            raise ValueError("new Lease changes fields outside the selected operation")

    def candidate(self, action, previous, funding, funding_vout, new, *, change=None):
        old = self.state(previous.outputs[0])
        self.check_transition(action, old, new)
        if (type(funding_vout) is not int or not 0 <= funding_vout < len(funding.outputs)
                or (funding_vout == 0 and previous.txid_wire() == funding.txid_wire())):
            raise ValueError("invalid distinct funding outpoint")
        outputs = [self.output(new)]
        if action == "renew":
            outputs.append(self.tx.Output(self.renewal_price, self.payments.p2pkh_lock(self.renewal_recipient)))
        if change is not None:
            amount, recipient = change
            if type(amount) is not int or not 0 < amount <= self.tx.MAX_MONEY or len(recipient) != 20:
                raise ValueError("invalid funding change")
            outputs.append(self.tx.Output(amount, self.payments.p2pkh_lock(recipient)))
        if sum(output.value for output in outputs[1:]) >= funding.outputs[funding_vout].value:
            raise ValueError("funding does not cover outputs and a positive fee")
        return self.tx.Transaction(
            (self.tx.Input(previous.txid_wire(), 0), self.tx.Input(funding.txid_wire(), funding_vout)),
            tuple(outputs),
        )



def compile_lease(*, amount=17_000, renewal_price=5_000, renewal_period=20,
                  renewal_recipient=bytes.fromhex("4f99bbf75707e44bc2afa65337dece914e817aac")):
    if (type(amount) is not int or type(renewal_price) is not int or type(renewal_period) is not int
            or not 0 < amount <= tx.MAX_MONEY or not 0 < renewal_price <= tx.MAX_MONEY - amount
            or not 1 <= renewal_period <= MAX_EXPIRY or len(renewal_recipient) != 20):
        raise ValueError("invalid Lease terms")
    bindings = {
        "lease-amount": amount.to_bytes(8, "little"), "renewal-price": renewal_price.to_bytes(8, "little"),
        "renewal-period": renewal_period.to_bytes(4, "little"), "renewal-recipient": renewal_recipient,
    }
    code = ScriptBuilder.from_file(SOURCE, bindings=bindings).emit("lease", b"")
    return LeaseTemplate(tx, payments, script, code, amount, renewal_price, renewal_period, renewal_recipient)
