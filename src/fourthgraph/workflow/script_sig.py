"""Build and reproduce an approved contract's unlocking script for one input."""

from fourthgraph.bsv.transaction import Transaction
from fourthgraph.workflow.project_contract import ContractError


REQUEST_SCHEMA = "4thgraph.script-sig-request/1"
BUILD_SCHEMA = "4thgraph.script-sig-build/1"
VERIFICATION_SCHEMA = "4thgraph.script-sig-verification/1"

_REQUIRED = {"schema", "parent_hex", "transaction_hex", "input_index", "path", "authorizations"}
_OPTIONAL = {"pubkey", "chronicle_active"}
_RECEIPT_FIELDS = {"schema", "status", "manifest_sha256", "module_sha256", "request", "script_sig"}


def _hex(value, field):
    if not isinstance(value, str):
        raise ValueError(f"{field} must be canonical lowercase hex")
    try:
        raw = bytes.fromhex(value)
    except ValueError:
        raise ValueError(f"{field} must be canonical lowercase hex") from None
    if raw.hex() != value:
        raise ValueError(f"{field} must be canonical lowercase hex")
    return raw


def _artifact_identity(contract):
    return {"manifest_sha256": contract.digest, "module_sha256": contract.package["module"]["sha256"]}


def build_receipt(contract, request):
    """Build one scriptSig and record the public request needed to reproduce it."""
    if (not isinstance(request, dict) or not _REQUIRED <= request.keys() <= _REQUIRED | _OPTIONAL
            or request["schema"] != REQUEST_SCHEMA):
        raise ValueError(f"expected a {REQUEST_SCHEMA} request")
    index, path = request["input_index"], request["path"]
    if type(index) is not int or index < 0:
        raise ValueError("input_index must be a nonnegative integer")
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path must be a nonempty string")
    chronicle_active = request.get("chronicle_active", False)
    if type(chronicle_active) is not bool:
        raise ValueError("chronicle_active must be a boolean")
    authorizations = request["authorizations"]
    if not isinstance(authorizations, list):
        raise ValueError("authorizations must be an array of hex strings")
    parent = Transaction.parse(_hex(request["parent_hex"], "parent_hex"))
    tx = Transaction.parse(_hex(request["transaction_hex"], "transaction_hex"))
    pubkey = _hex(request.get("pubkey", ""), "pubkey")
    authorization_bytes = tuple(_hex(value, f"authorizations[{i}]") for i, value in enumerate(authorizations))
    script_sig = contract.build_script_sig(parent, tx, index, path, pubkey, authorizations=authorization_bytes,
                                           chronicle_active=chronicle_active)
    return {"schema": BUILD_SCHEMA, "status": "built", **_artifact_identity(contract),
            "request": {**request, "authorizations": authorizations.copy()}, "script_sig": script_sig.hex()}


def verify_receipt(contract, receipt):
    """Match a recorded build to the approved artifacts and a fresh execution."""
    if (not isinstance(receipt, dict) or receipt.keys() != _RECEIPT_FIELDS
            or receipt["schema"] != BUILD_SCHEMA or receipt["status"] != "built"):
        raise ValueError(f"expected a {BUILD_SCHEMA} receipt")
    identity = _artifact_identity(contract)
    if any(receipt[key] != value for key, value in identity.items()):
        raise ContractError("ReceiptMismatch", "receipt artifact digests differ from the approved contract")
    if receipt != build_receipt(contract, receipt["request"]):
        raise ContractError("ReceiptMismatch", "receipt differs from the reproduced scriptSig build")
    return {"schema": VERIFICATION_SCHEMA, "status": "verified", **identity}
