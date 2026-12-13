"""Project one transaction using the wallet's already-authorized asset observations."""

from dataclasses import asdict, dataclass
from hashlib import sha256

from shared.transaction import Transaction


@dataclass(frozen=True)
class WalletOutput:
    """Output evidence from the selected protocol and wallet view. None means unknown."""

    output_sha256: str
    owned_units: int | None
    received_units: int | None
    sent_units: int | None
    change_units: int | None


def _units(value):
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError("wallet asset observations require nonnegative integer units")
    return value


def _total(values):
    return None if None in values else sum(values)


def _fee(transaction, parents):
    if not transaction.inputs:
        return None
    amounts = []
    for txin in transaction.inputs:
        parent = parents.get(txin.txid[::-1].hex())
        if parent is None:
            return None
        if parent.txid_wire() != txin.txid or txin.vout >= len(parent.outputs):
            raise ValueError("funding evidence does not match the exact previous output")
        amounts.append(parent.outputs[txin.vout].value)
    fee = sum(amounts) - sum(output.value for output in transaction.outputs)
    return fee if fee >= 0 else None


def transaction_activity(transaction: Transaction, *, asset_id, wallet_inputs, wallet_outputs,
                         visible_parents=None, receipt=None):
    """Return exact transaction rows for one asset and one wallet-authorized view.

    Supply only observations the wallet may see, already attributed by the
    protocol and host. An explicit zero is an observed absence. Missing rows
    stay unknown. Outgoing units must be attributed to this wallet, including
    when multiple participants funded a transaction. The caller's evidence
    distinguishes newly received units from change.
    """
    points = tuple(f"{txin.txid[::-1].hex()}:{txin.vout}" for txin in transaction.inputs)
    if len(set(points)) != len(points):
        raise ValueError("transaction repeats an input outpoint")
    if not wallet_inputs.keys() <= set(points) or not wallet_outputs.keys() <= set(range(len(transaction.outputs))):
        raise ValueError("wallet observations refer to another transaction input or output")

    txid = transaction.txid()
    inputs = [{"vin": index, "outpoint": point, "owned_units": _units(wallet_inputs.get(point))}
              for index, point in enumerate(points)]
    outputs = []
    for vout, output in enumerate(transaction.outputs):
        digest = sha256(output.serialize()).hexdigest()
        observed = wallet_outputs.get(vout)
        if observed is not None and observed.output_sha256 != digest:
            raise ValueError("wallet evidence does not match the serialized transaction output")
        units = {kind: _units(getattr(observed, kind, None))
                 for kind in ("owned_units", "received_units", "sent_units", "change_units")}
        outputs.append({"outpoint": f"{txid}:{vout}", "vout": vout, "output_sha256": digest, **units})

    if receipt is not None and receipt.outpoint not in {row["outpoint"] for row in outputs}:
        raise ValueError("receipt evidence refers to another transaction output")
    before = _total([row["owned_units"] for row in inputs])
    after = _total([row["owned_units"] for row in outputs])
    fields = ("received_units", "sent_units", "change_units")
    return {
        "txid": txid, "asset_id": asset_id, "inputs": inputs, "outputs": outputs,
        **{field: _total([row[field] for row in outputs]) for field in fields},
        "net_units": after - before if before is not None and after is not None else None,
        "bsv_fee_satoshis": _fee(transaction, visible_parents or {}),
        "receipt_outpoint": receipt.outpoint if receipt else None,
        "semantics": receipt.provenance if receipt else None,
        "inclusion": asdict(receipt.inclusion) if receipt and receipt.inclusion else None,
    }
