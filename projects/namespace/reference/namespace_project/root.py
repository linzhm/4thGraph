"""Fixed-slot Root and OPEN construction; funding signer is supplied by caller."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from ._origin import load_fourthgraph
from .auction import PairState, SIGHASH, compile_pair, ScriptBuilder

script_listing = load_fourthgraph("fourthgraph.bsv.artifacts").script_listing

SOURCE = Path(__file__).resolve().parents[2] / "forth" / "root.fth"

@dataclass(frozen=True)
class RootTemplate:
    pair: object
    root_lock: bytes
    free_lock: bytes
    root_amount: int
    round_domain: bytes
    minimum_price: int

    def allocate(self, parent, vout=0):
        tx = self.pair.tx
        return tx.Transaction(
            (tx.Input(parent.txid_wire(), vout),),
            (tx.Output(self.pair.credential_amount, self.free_lock),),
        )

    def allocation_witness(self, candidate, parent):
        actual = candidate.inputs[0]
        output = parent.outputs[actual.vout]
        if actual.txid != parent.txid_wire() or output.script != self.root_lock:
            raise ValueError("allocation requires the actual Root prevout")
        preimage = self.pair.tx.preimage_forkid(candidate, 0, output.value, output.script, SIGHASH)
        return candidate.with_script(0, self.pair.script.push(preimage))

    def first_state(self, free, leader, zone, price, *, vout=0):
        outpoint = self.pair.tx.Input(free.txid_wire(), vout).outpoint()
        return PairState(sha256(self.round_domain + outpoint).digest(), leader, zone, price)

    def opening(self, free, funding, state, *, free_vout=0, funding_vout=0):
        tx = self.pair.tx
        return tx.Transaction(
            (tx.Input(free.txid_wire(), free_vout), tx.Input(funding.txid_wire(), funding_vout)),
            self.pair.pair_outputs(state),
        )

    def opening_witness(self, candidate, free, funding, signer, state, *, code=None):
        """Build OPEN using an external funding signer over this frozen candidate."""
        tx = self.pair.tx
        # Freeze all caller-owned collections and bind the signer to exactly these bytes.
        candidate = tx.Transaction.parse(candidate.serialize())
        free = tx.Transaction.parse(free.serialize())
        funding = tx.Transaction.parse(funding.serialize())
        if len(candidate.inputs) != 2 or any(item.script for item in candidate.inputs):
            raise ValueError("opening requires two unsigned inputs in one frozen candidate")
        free_input, funding_input = candidate.inputs
        if (free_input.txid != free.txid_wire() or funding_input.txid != funding.txid_wire()
                or free_input.outpoint() == funding_input.outpoint()):
            raise ValueError("opening witnesses require distinct actual parent outputs")
        if free_input.vout >= len(free.outputs) or funding_input.vout >= len(funding.outputs):
            raise ValueError("opening selects a nonexistent previous output")
        output = free.outputs[free_input.vout]
        original_funding = funding.outputs[funding_input.vout]
        if output.script != self.free_lock or output.value != self.pair.credential_amount:
            raise ValueError("opening input is not the selected Free output")
        if any(row["op"] == "OP_CODESEPARATOR" for row in script_listing(original_funding.script)):
            raise ValueError("funding OP_CODESEPARATOR requires an explicit signing path")
        total = output.value + original_funding.value
        if total > tx.MAX_MONEY or sum(item.value for item in candidate.outputs) > total:
            raise ValueError("opening outputs exceed the actual input amounts")
        preimage = tx.preimage_forkid(candidate, 0, output.value, output.script, SIGHASH)
        funding_preimage = tx.preimage_forkid(candidate, 1, original_funding.value, original_funding.script, SIGHASH)
        funding_script = signer(funding, candidate, 1, tx.hash256(funding_preimage))
        if not isinstance(funding_script, bytes) or not funding_script:
            raise ValueError("funding signer must return a nonempty scriptSig")
        incoming = (funding_input.outpoint(), state.next_fields(), self.pair.code if code is None else code, preimage)
        witness = b"".join(self.pair.script.push(item) for item in incoming)
        return candidate.with_script(0, witness).with_script(1, funding_script)


def compile_root(*, chain_id, payout_hash, minimum_price=10_000, allocation_fee=1_000,
                 close_height=110, expiry_height=210, lease_amount=17_000, lease_code=None,
                 credential_amount=20_000):
    pair = compile_pair(payout_hash=payout_hash, close_height=close_height,
                        expiry_height=expiry_height, lease_amount=lease_amount, lease_code=lease_code,
                        credential_amount=credential_amount)

    root_amount = pair.credential_amount + allocation_fee
    if len(chain_id) != 32 or not 0 < root_amount <= pair.tx.MAX_MONEY or allocation_fee <= 0:
        raise ValueError("invalid chain identifier or allocation reserve")
    if not 0 < minimum_price <= pair.tx.MAX_MONEY - pair.credential_amount:
        raise ValueError("invalid opening price floor")
    code_hash = sha256(pair.code).digest()
    minimum = minimum_price.to_bytes(8, "little")
    round_domain = sha256(b"YNS pair fixed pay/g1 v1\x00" + chain_id + code_hash + minimum).digest()
    bindings = {
        "root-amount": root_amount.to_bytes(8, "little"),
        "credential-amount": pair.credential_amount.to_bytes(8, "little"),
        "free-outputs": bytes(32),
        "round-domain": round_domain,
        "pair-code-hash": code_hash,
        "minimum-price": minimum,
    }
    free_lock = ScriptBuilder.from_file(SOURCE, bindings=bindings).emit("open-auction", b"")
    bindings["free-outputs"] = pair.tx.hash256(pair.tx.Output(pair.credential_amount, free_lock).serialize())
    root_lock = ScriptBuilder.from_file(SOURCE, bindings=bindings).emit("allocate", b"")
    return RootTemplate(pair, root_lock, free_lock, root_amount, round_domain, minimum_price)
