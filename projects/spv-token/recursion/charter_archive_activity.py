"""Project one frozen Two-Slot transfer through the wallet-scoped Foundry SDK."""

from hashlib import sha256
import json
import lzma

from charter_two_slot_case import ARCHIVE_SHA256, SUMMARY_SHA256, TWO_SLOT_PIN, approved_bytes, checked_bytes
import prepared_lifecycle_wire as codec
from shared.token_activity import WalletOutput, transaction_activity
from shared.transaction import Transaction, blob
from statement import AssetDescriptor


PAYMENT_CASE = "alice-to-bob"
PAYMENT_TXID = "7c24c92c5d5f41c02ecd8a1479530b68c53e0405a6e3f596d25fc434d9a46184"


def _funding_scope(ownership):
    # Different contributors or a hidden parent prevent direction attribution.
    if not ownership or None in ownership or len(set(ownership)) != 1:
        return None
    return ownership[0]


def archived_transfer_activity(archive, *, wallet_owners, visible_prevouts):
    """Use permission-scoped owner keys and display outpoints supplied by the wallet."""
    checked_bytes(codec.__loader__.get_data(codec.__file__), TWO_SLOT_PIN.artifact_sha256, "wire codec")
    report = json.loads(approved_bytes(archive / "summary.json", SUMMARY_SHA256, "summary"))
    raw_packets = approved_bytes(archive / "packets.json.xz", ARCHIVE_SHA256, "packet archive")
    packets = json.loads(lzma.decompress(raw_packets))
    item = packets["actions"][PAYMENT_CASE]
    action = report["actions"][PAYMENT_CASE]
    tx = Transaction.parse(bytes.fromhex(item["payment"]["raw"]))
    if (tx.txid() != PAYMENT_TXID or report["transactions"][PAYMENT_CASE]["txid"] != PAYMENT_TXID
            or action["action"] != codec.TRANSFER or len(tx.inputs) != 4 or len(tx.outputs) != 4):
        raise ValueError("unexpected pinned Two-Slot transfer layout")

    parents = [Transaction.parse(bytes.fromhex(parent["raw"])) for parent in item["parents"]]
    prevouts = [f"{vin.txid[::-1].hex()}:{vin.vout}" for vin in tx.inputs]
    if (len(parents) != len(tx.inputs)
            or any(parent.txid_wire() != vin.txid or vin.vout >= len(parent.outputs)
                   for parent, vin in zip(parents, tx.inputs, strict=True))
            or [vin.outpoint().hex() for vin in tx.inputs[2:]] != action["actual_outpoints"]):
        raise ValueError("archive parents differ from the selected transfer's actual inputs")
    policy = sha256(blob(parents[0].outputs[tx.inputs[0].vout].script)).digest()
    if policy.hex() != TWO_SLOT_PIN.profile_sha256:
        raise ValueError("unapproved Charter Two-Slot transfer policy")

    token_inputs = [codec.read_state(parent.outputs[vin.vout], policy)
                    for parent, vin in zip(parents[2:], tx.inputs[2:], strict=True)]
    token_outputs = [codec.read_state(output, policy) for output in tx.outputs[:2]]
    if (any(state.kind != codec.ACTIVE for state in token_inputs + token_outputs)
            or [state.encode().hex() for state in token_outputs] != action["authorized_outputs"]
            or sum(state.units for state in token_inputs) != sum(state.units for state in token_outputs)):
        raise ValueError("archived transfer state or units differ from the approved action")

    wallet_inputs = {point: 0 for point in prevouts[:2] if point in visible_prevouts}
    ownership = []
    for point, state in zip(prevouts[2:], token_inputs, strict=True):
        own = state.owner in wallet_owners if point in visible_prevouts else None
        ownership.append(own)
        if own is not None:
            wallet_inputs[point] = state.units if own else 0

    source_in_scope = _funding_scope(ownership)
    returns_to = {state.owner for state in token_inputs} if source_in_scope is True else set()
    external_recipient = any(state.owner not in wallet_owners for state in token_outputs)
    wallet_outputs = {}
    for vout, state in enumerate(token_outputs):
        owned = state.units if state.owner in wallet_owners else 0
        if source_in_scope is None:
            received = sent = change = None
        elif source_in_scope:
            received, sent = 0, state.units - owned
            change = owned if external_recipient and state.owner in returns_to else (None if owned else 0)
        else:
            received, sent, change = owned, 0, 0
        wallet_outputs[vout] = WalletOutput(
            sha256(tx.outputs[vout].serialize()).hexdigest(), owned, received, sent, change)
    for vout in (2, 3):
        wallet_outputs[vout] = WalletOutput(sha256(tx.outputs[vout].serialize()).hexdigest(), 0, 0, 0, 0)

    asset_data = dict(report["asset"])
    for name in ("issuance_outpoint", "reserve_asset", "policy_id"):
        asset_data[name] = bytes.fromhex(asset_data[name])
    allowed_parents = {parent.txid(): parent for parent in parents} if set(prevouts) <= visible_prevouts else {}
    activity = transaction_activity(tx, asset_id=AssetDescriptor(**asset_data).asset_id().hex(),
                                    wallet_inputs=wallet_inputs, wallet_outputs=wallet_outputs,
                                    visible_parents=allowed_parents)
    return {**activity, "profile_sha256": policy.hex(), "source": "pinned-regtest-archive",
            "case": PAYMENT_CASE}
