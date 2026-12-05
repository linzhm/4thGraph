"""Build and audit a ColorRoot transaction body before proof and signature assembly."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import new, sha256

from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.script import is_compressed_public_key
from fourthgraph.bsv.spend import SignRequest, UTXO, build_spend, signing_request
from fourthgraph.bsv.transaction import FORKID, SIGHASH_ALL, Outpoint, Output, Transaction

from check_policy import validate_units
from fee_budget import CARRIER_SATS, FeeBudget, check_fee_budget, plan_fee_budget


SIGHASH = FORKID | SIGHASH_ALL
TRANSFERS = {(1, 1): "transfer-units", (1, 2): "split-units", (2, 1): "merge-units"}


@dataclass(frozen=True)
class TokenState:
    anchor: Outpoint
    rule_id: str
    units: int
    owner_key: bytes


@dataclass(frozen=True)
class ReceiptProfile:
    profile_id: str
    verifier_build: str
    verification_key_sha256: str

    def __post_init__(self):
        digest = self.verification_key_sha256
        if (not self.profile_id or not self.verifier_build or type(digest) is not str
                or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)):
            raise ValueError("expected local receipt profile, verifier build and lowercase VK SHA-256")


@dataclass(frozen=True)
class TransferPolicy:
    anchor: Outpoint
    rule_id: str
    # Installed by the locally approved lock profile. Decode a complete
    # canonical lock or return None for a different template. This opens the
    # lock state only. SPV Token verifies its provenance separately.
    open_token_lock: Callable[[bytes], TokenState | None]
    receipt_profile: ReceiptProfile | None = None
    approved_auxiliary_inputs: tuple[Outpoint, ...] = ()
    approved_auxiliary_outputs: tuple[Output, ...] = ()


@dataclass(frozen=True)
class TokenInput:
    vin: int
    utxo: UTXO
    state: TokenState


@dataclass(frozen=True)
class TokenOutput:
    vout: int
    state: TokenState


@dataclass(frozen=True)
class TransferIntent:
    tx: Transaction
    token_inputs: tuple[TokenInput, ...]
    token_outputs: tuple[TokenOutput, ...]
    sponsor_vin: int
    sponsor: UTXO
    auxiliary_vins: tuple[int, ...]
    auxiliary_vouts: tuple[int, ...]
    carrier_refund_vout: int | None
    sponsor_change_vout: int | None
    budget: FeeBudget
    receipt_profile: ReceiptProfile | None

    def sponsor_signing_request(self, public_key: bytes) -> SignRequest:
        """Ask the BSV sponsor to authorize the full ordered transaction."""
        script = _owner_lock(public_key)
        if self.sponsor.output.script != script:
            raise ValueError("sponsor public key does not match the actual fee input")
        return signing_request("colorroot-transfer", self.tx, self.sponsor_vin, self.sponsor,
                               "sponsor", public_key, SIGHASH, script)


def _check_transaction_body(tx):
    if tx.version != 2 or tx.locktime != 0 or any(i.sequence != 0xffffffff for i in tx.inputs):
        raise ValueError("unexpected transaction version, locktime or sequence")
    if (type(tx.inputs) is not tuple or type(tx.outputs) is not tuple
            or any(type(i.script) is not bytes or type(i.txid) is not bytes for i in tx.inputs)
            or any(type(o.script) is not bytes for o in tx.outputs)):
        raise ValueError("expected immutable transaction inputs and output scripts")
    tx.serialize()


def _owner_lock(public_key):
    if not is_compressed_public_key(public_key):
        raise ValueError("expected a valid compressed public key")
    return p2pkh_lock(new("ripemd160", sha256(public_key).digest()).digest())


def _is_p2pkh(script):
    return len(script) == 25 and script[:3] == b"\x76\xa9\x14" and script[-2:] == b"\x88\xac"


def _token_state(policy, output, location):
    state = policy.open_token_lock(output.script)
    if state is not None:
        if _is_p2pkh(output.script):
            raise ValueError(f"{location} overlaps the ordinary P2PKH format")
        if state.anchor != policy.anchor or state.rule_id != policy.rule_id:
            raise ValueError(f"{location} has a different issuance anchor or rule")
        if not is_compressed_public_key(state.owner_key):
            raise ValueError(f"{location} has an invalid holder key")
        if output.value != CARRIER_SATS:
            raise ValueError(f"{location} has a noncanonical carrier value")
    return state


def _input_roles(tx, previous, policy):
    if not policy.rule_id:
        raise ValueError("a locally selected rule is required")
    resolved = {}
    for utxo in previous:
        if type(utxo.vout) is not int or not 0 <= utxo.vout < len(utxo.parent.outputs):
            raise ValueError("previous output index is out of range")
        if utxo.outpoint in resolved:
            raise ValueError("previous output supplied twice")
        resolved[utxo.outpoint] = utxo
    approved = set(policy.approved_auxiliary_inputs)
    if len(approved) != len(policy.approved_auxiliary_inputs):
        raise ValueError("auxiliary outpoint approved twice")

    tokens = []
    auxiliary = []
    sponsor = None
    visited = set()
    for i, txin in enumerate(tx.inputs):
        point = Outpoint(txin.txid, txin.vout)
        if point in visited:
            raise ValueError(f"duplicate outpoint at vin {i}")
        visited.add(point)
        if point == policy.anchor:
            raise ValueError(f"issuance anchor at vin {i} is reserved for issuance")
        prev = resolved.get(point)
        if prev is None:
            raise ValueError(f"no authenticated parent for vin {i}")
        output = prev.output
        state = _token_state(policy, output, f"vin {i}")
        if point in approved:
            if state is not None or _is_p2pkh(output.script):
                raise ValueError(f"auxiliary role overlaps token or sponsor role at vin {i}")
            auxiliary.append((i, prev))
        elif state is not None:
            tokens.append(TokenInput(i, prev, state))
        elif _is_p2pkh(output.script):
            if sponsor is not None:
                raise ValueError("the transfer requires exactly one P2PKH sponsor input")
            sponsor = (i, prev)
        else:
            raise ValueError(f"unsupported input lock at vin {i}")

    if visited != set(resolved):
        raise ValueError("supplied parent output is unused")
    if approved - visited:
        raise ValueError("approved auxiliary outpoint is missing")
    if sponsor is None:
        raise ValueError("the transfer requires a P2PKH sponsor input")
    return tuple(tokens), sponsor, tuple(auxiliary)


def _token_outputs(outputs, policy):
    tokens = []
    for i, output in enumerate(outputs):
        state = _token_state(policy, output, f"vout {i}")
        if state is not None:
            if i != len(tokens):
                raise ValueError(f"token output at vout {i} follows a non-token output")
            tokens.append(TokenOutput(i, state))
    return tuple(tokens)


def _refund_lock(tokens, carrier_release, refund_key):
    if not carrier_release:
        if refund_key is not None:
            raise ValueError("carrier refund destination supplied without a carrier release")
        return None
    if refund_key is None or not any(item.state.owner_key == refund_key for item in tokens):
        raise ValueError("select one input holder to receive the released carrier satoshis")
    return _owner_lock(refund_key)


def _auxiliary_outputs(policy, outputs):
    for output in outputs:
        if _token_state(policy, output, "auxiliary output") is not None or _is_p2pkh(output.script):
            raise ValueError("auxiliary output overlaps a token or ordinary payment output")
        output.serialize()
    return outputs


def build_transfer(previous: tuple[UTXO, ...], token_outputs: tuple[Output, ...], *,
                   policy: TransferPolicy, fee_sats: int, refund_key: bytes | None = None) -> TransferIntent:
    """Assemble a body. The SPV Token adapter supplies the actual compiled locks."""
    auxiliary_outputs = _auxiliary_outputs(policy, policy.approved_auxiliary_outputs)
    if len(_token_outputs(token_outputs, policy)) != len(token_outputs):
        raise ValueError("payment and token change must use the approved token lock")
    draft = build_spend(previous, (*token_outputs, *auxiliary_outputs))
    tokens, (_, sponsor), auxiliary = _input_roles(draft, previous, policy)
    budget = plan_fee_budget(
        tuple(item.utxo.output.value for item in tokens), tuple(item.value for item in token_outputs),
        sponsor.output.value, fee_sats=fee_sats,
        auxiliary_input_sats=tuple(item.output.value for _, item in auxiliary),
        auxiliary_output_sats=tuple(item.value for item in auxiliary_outputs),
    )
    refund = _refund_lock(tokens, budget.carrier_refund_sats, refund_key)
    refunds = (Output(budget.carrier_refund_sats, refund),) if refund is not None else ()
    change = (Output(budget.sponsor_change_sats, sponsor.output.script),) if budget.sponsor_change_sats else ()
    tx = build_spend(previous, (*draft.outputs, *refunds, *change))
    return check_transfer(tx, previous, policy=policy, fee_sats=fee_sats, refund_key=refund_key)


def check_transfer(tx: Transaction, previous: tuple[UTXO, ...], *, policy: TransferPolicy,
                   fee_sats: int, refund_key: bytes | None = None) -> TransferIntent:
    """Preflight only. The result carries no signature, proof or chain verdict."""
    if type(fee_sats) is not int:
        raise ValueError("expected an approved miner fee in satoshis")
    _check_transaction_body(tx)
    auxiliary_outputs = _auxiliary_outputs(policy, policy.approved_auxiliary_outputs)
    tokens, (sponsor_index, sponsor), auxiliary = _input_roles(tx, previous, policy)
    outputs = _token_outputs(tx.outputs, policy)
    shape = len(tokens), len(outputs)
    entry = TRANSFERS.get(shape)
    if entry is None:
        raise ValueError(f"unsupported token input/output shape {shape}")
    units = tuple(item.state.units for item in (*tokens, *outputs))
    if not validate_units(entry, units):
        raise ValueError(f"Forth conservation check rejected {entry}")

    auxiliary_start = len(outputs)
    ordinary_start = auxiliary_start + len(auxiliary_outputs)
    if tx.outputs[auxiliary_start:ordinary_start] != auxiliary_outputs:
        raise ValueError("auxiliary outputs differ from the locally approved ordered outputs")
    refund_script = _refund_lock(tokens, len(tokens) > len(outputs), refund_key)
    remaining = tx.outputs[ordinary_start:]
    refund_vout = None
    refund_sats = 0
    if refund_script is not None:
        if not remaining or remaining[0].script != refund_script:
            raise ValueError("missing or incorrect carrier refund output")
        refund_vout = ordinary_start
        refund_sats = remaining[0].value
        remaining = remaining[1:]
    if len(remaining) > 1 or any(o.script != sponsor.output.script or o.value == 0 for o in remaining):
        raise ValueError("incorrect sponsor change output or unexpected extra output")
    sponsor_change = remaining[0].value if remaining else 0
    budget = check_fee_budget(
        tuple(item.utxo.output.value for item in tokens), tuple(tx.outputs[item.vout].value for item in outputs),
        sponsor.output.value, carrier_refund_sats=refund_sats, sponsor_change_sats=sponsor_change,
        auxiliary_input_sats=tuple(item.output.value for _, item in auxiliary),
        auxiliary_output_sats=tuple(item.value for item in auxiliary_outputs),
        expected_fee_sats=fee_sats,
    )
    change_vout = ordinary_start + int(refund_vout is not None) if remaining else None
    return TransferIntent(tx, tokens, outputs, sponsor_index, sponsor,
                          tuple(i for i, _ in auxiliary), tuple(range(auxiliary_start, ordinary_start)),
                          refund_vout, change_vout, budget, policy.receipt_profile)
