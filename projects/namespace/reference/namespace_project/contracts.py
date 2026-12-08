"""Approved namespace WASM contracts and externally authorized transaction construction.

This module builds transaction witnesses; it does not verify Script, inclusion,
currentness, or the identities of signers. Callers choose and approve both
manifests independently and verify the completed transaction before use.
"""
from hashlib import sha256
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[4]
SOURCE = (ROOT / "src").resolve()
PROJECT_SOURCE = Path(__file__).resolve().parent


def _check_loaded_origins():
    for name, module in tuple(sys.modules.items()):
        if module is None:
            continue
        if name == "fourthgraph" or name.startswith("fourthgraph."):
            approved = SOURCE
        elif name == "namespace_project" or name.startswith("namespace_project."):
            approved = PROJECT_SOURCE
        else:
            continue
        file = getattr(module, "__file__", None)
        if not file or not Path(file).resolve().is_relative_to(approved):
            raise ImportError(f"{name} was loaded outside the namespace checkout")
        for directory in getattr(module, "__path__", ()):
            if not Path(directory).resolve().is_relative_to(approved):
                raise ImportError(f"{name} has a package path outside the namespace checkout")


_check_loaded_origins()
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))
import fourthgraph
from fourthgraph.bsv import artifacts, transaction
from fourthgraph.workflow import project_contract
_check_loaded_origins()

ProjectContract = project_contract.ProjectContract
ContractError = project_contract.ContractError

PAIR_SLOTS = [("role", 2, 1), ("round", 3, 32), ("leader", 35, 20), ("zone", 55, 32), ("price", 87, 8)]
LEASE_SLOTS = [("round", 2, 32), ("owner", 34, 20), ("zone", 54, 32), ("expiry", 86, 4)]


def _approved(path, digest, profile, role, paths, slots, offset, signatures):
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("manifest approval must be a lowercase SHA-256 digest")
    contract = ProjectContract(path, digest)
    package = contract.package
    expected_slots = [{"name": name, "offset": start, "length": size} for name, start, size in slots]
    expected_paths = {name: {"mode": 0x41, "script_code_offset": offset, "signatures": signatures} for name in paths}
    if (package.get("profile") != profile or package.get("role") != role
            or package.get("template_version") != "1" or package.get("parameters") != expected_slots
            or package.get("paths") != expected_paths
            or package.get("optional_exports") != ["build_script_pubkey"]):
        raise ValueError(f"approved {role} package has an unexpected profile or authorization policy")
    return contract


def _frozen(value, name):
    if not isinstance(value, transaction.Transaction):
        raise TypeError(f"{name} must be a 4thGraph Transaction")
    return transaction.Transaction.parse(value.serialize())


def _candidate(value, count):
    candidate = _frozen(value, "candidate")
    if len(candidate.inputs) != count or any(item.script for item in candidate.inputs):
        raise ValueError("candidate must contain the expected unsigned inputs")
    if len({item.outpoint() for item in candidate.inputs}) != count:
        raise ValueError("candidate inputs must be distinct")
    return candidate


def _previous(parent, candidate, index):
    parent = _frozen(parent, "parent")
    item = candidate.inputs[index]
    if item.txid != parent.txid_wire() or item.vout >= len(parent.outputs):
        raise ValueError("actual parent does not fund the candidate input")
    return parent, parent.outputs[item.vout]


def _funding_request(parent, candidate, index, signer):
    parent, previous = _previous(parent, candidate, index)
    if not callable(signer):
        raise TypeError("funding signer callback is required")
    # Execution-dependent CODESEPARATOR scriptCode selection is not inferred.
    if any(row["op"] == "OP_CODESEPARATOR" for row in artifacts.script_listing(previous.script)):
        raise ValueError("funding Script with OP_CODESEPARATOR requires an explicit signing path")
    digest = transaction.hash256(transaction.preimage_forkid(candidate, index, previous.value, previous.script, 0x41))
    return parent, previous.value, digest


def _funding_signature(signer, parent, candidate, index, digest):
    witness = signer(parent, candidate, index, digest)
    if not isinstance(witness, bytes) or not witness:
        raise ValueError("funding signer must return a nonempty complete scriptSig as bytes")
    return witness


def _totals(values, candidate):
    incoming = sum(values)
    outgoing = sum(output.value for output in candidate.outputs)
    if any(type(value) is not int or not 0 <= value <= transaction.MAX_MONEY for value in values):
        raise ValueError("invalid input amount")
    if incoming > transaction.MAX_MONEY or outgoing > incoming:
        raise ValueError("candidate output amounts exceed its actual inputs")


def _verify(candidate, verify):
    if verify is not None:
        if not callable(verify):
            raise TypeError("verification callback must be callable")
        if verify(candidate) is not True:
            raise ValueError("independent transaction verification rejected the spend")
    return candidate


class NamespaceContracts:
    """Bound paired-auction and Lease packages for one compiled policy.

    ``program`` and ``lease`` are independently selected Root/Lease templates.
    Signing callbacks receive ``(parent, frozen_candidate, input_index, digest)``.
    The digest uses ForkID | ALL (0x41); a funding callback returns a complete
    scriptSig, while an owner callback returns DER signature plus sighash byte.
    With no ``verify`` callback, returned transactions have not been verified.
    """

    def __init__(self, pair_manifest, pair_sha256, lease_manifest, lease_sha256, *, program, lease):
        pair = _approved(pair_manifest, pair_sha256, "yns-paired-lease-fixture", "auction_pair",
                         ("bid", "settle"), PAIR_SLOTS, 96, 0)
        control = _approved(lease_manifest, lease_sha256, "yns-lease-fixture", "lease",
                            ("update", "transfer", "renew"), LEASE_SLOTS, 91, 1)
        try:
            pair_policy = pair.package["forth_inputs"]["settlement_policy"]
            lease_policy = control.package["forth_inputs"]["settlement_policy"]
            pair_template = program.pair
            consistent = (
                pair.package.get("persistent_lease") is True
                and pair.template == b"\x4c\x5d" + bytes(93) + b"\xab" + pair_template.code
                and control.template == b"\x4c\x58" + bytes(88) + b"\xab" + lease.code
                and bytes.fromhex(pair_policy["lease_code"]) == lease.code == pair_template.lease_code
                and pair.package["forth_inputs"]["lease_template_sha256"] == sha256(control.template).hexdigest()
                and pair_policy["paths"] == pair.package["paths"]
                and lease_policy["paths"] == control.package["paths"]
                and pair_policy["credential_amount"] == pair_template.credential_amount == pair.package["credential_amount"]
                and pair_policy["lease_amount"] == pair_template.lease_amount == lease.amount == lease_policy["lease_amount"]
                and pair_policy["close_height"] == pair_template.close_height
                and pair_policy["expiry_height"] == pair_template.expiry_height
                and bytes.fromhex(pair_policy["payout_hash"]) == pair_template.payout_hash
                and lease_policy["renewal_price"] == lease.renewal_price
                and lease_policy["renewal_period"] == lease.renewal_period
                and bytes.fromhex(lease_policy["renewal_recipient"]) == lease.renewal_recipient
            )
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError("approved packages lack the expected namespace policy") from error
        if not consistent:
            raise ValueError("approved packages do not match the selected namespace policy")
        self.pair_contract = pair
        self.lease_contract = control

    def pair_lock(self, params):
        c = self.pair_contract
        return c.build_script_pubkey(c.package["profile"] + "@" + c.package["template_version"], params)

    def lease_lock(self, params):
        c = self.lease_contract
        return c.build_script_pubkey(c.package["profile"] + "@" + c.package["template_version"], params)

    def recognize_pair(self, parent, vout):
        return self.pair_contract.recognize(_frozen(parent, "parent"), vout)

    def recognize_lease(self, parent, vout, pubkey=b""):
        return self.lease_contract.recognize(_frozen(parent, "parent"), vout, pubkey)

    def prepare_pair(self, parent, candidate, path, *, funding_parent=None):
        """Return both independently checked signing materials for one frozen candidate."""
        if path not in ("bid", "settle"):
            raise ValueError("expected bid or settle")
        candidate = _candidate(candidate, 3 if path == "bid" else 2)
        parent, first = _previous(parent, candidate, 0)
        _, second = _previous(parent, candidate, 1)
        values = [first.value, second.value]
        if path == "bid":
            _, funding = _previous(funding_parent, candidate, 2)
            values.append(funding.value)
        elif funding_parent is not None:
            raise ValueError("settlement has no funding input")
        _totals(values, candidate)
        return tuple(self.pair_contract.prepare(parent, candidate, i, path) for i in (0, 1))

    def prepare_lease(self, parent, candidate, path, pubkey, *, funding_parent):
        """Return checked Lease owner signing materials for one frozen candidate."""
        if path not in ("update", "transfer", "renew"):
            raise ValueError("expected update, transfer or renew")
        if not isinstance(pubkey, bytes):
            raise TypeError("public key must be bytes")
        candidate = _candidate(candidate, 2)
        parent, previous = _previous(parent, candidate, 0)
        _, funding = _previous(funding_parent, candidate, 1)
        _totals([previous.value, funding.value], candidate)
        return self.lease_contract.prepare(parent, candidate, 0, path, pubkey)

    def pair_spend(self, parent, candidate, path, *, funding_parent=None, funding_signer=None, verify=None):
        if path not in ("bid", "settle"):
            raise ValueError("expected bid or settle")
        if verify is not None and not callable(verify):
            raise TypeError("verification callback must be callable")
        candidate = _candidate(candidate, 3 if path == "bid" else 2)
        parent0, prev0 = _previous(parent, candidate, 0)
        parent1, prev1 = _previous(parent, candidate, 1)
        if parent0 != parent1:
            raise ValueError("paired inputs must have the same parent")
        # Prepare both policy inputs against the exact same unsigned candidate.
        self.prepare_pair(parent0, candidate, path, funding_parent=funding_parent)
        witnesses = [self.pair_contract.build_script_sig(parent0, candidate, i, path) for i in (0, 1)]
        values = [prev0.value, prev1.value]
        if path == "bid":
            funding_parent, amount, digest = _funding_request(funding_parent, candidate, 2, funding_signer)
            _totals([*values, amount], candidate)
            witnesses.append(_funding_signature(funding_signer, funding_parent, candidate, 2, digest))
        else:
            if funding_parent is not None or funding_signer is not None:
                raise ValueError("settlement has no funding signer")
            _totals(values, candidate)
        result = candidate
        for index, witness in enumerate(witnesses):
            result = result.with_script(index, witness)
        return _verify(result, verify)

    def lease_spend(self, parent, candidate, path, pubkey, *, owner_signer, funding_parent, funding_signer, verify=None):
        if path not in ("update", "transfer", "renew"):
            raise ValueError("expected update, transfer or renew")
        if verify is not None and not callable(verify):
            raise TypeError("verification callback must be callable")
        candidate = _candidate(candidate, 2)
        parent, previous = _previous(parent, candidate, 0)
        funding_parent, funding_value, funding_digest = _funding_request(funding_parent, candidate, 1, funding_signer)
        _totals([previous.value, funding_value], candidate)
        if not isinstance(pubkey, bytes) or not callable(owner_signer):
            raise TypeError("public key and owner signer callback are required")
        prepared = self.prepare_lease(parent, candidate, path, pubkey, funding_parent=funding_parent)
        signature = owner_signer(parent, candidate, 0, bytes.fromhex(prepared["digest"]))
        if not isinstance(signature, bytes) or not signature:
            raise ValueError("owner signer must return DER signature plus sighash byte as bytes")
        witness = self.lease_contract.build_script_sig(parent, candidate, 0, path, pubkey, authorizations=(signature,))
        funding_script = _funding_signature(funding_signer, funding_parent, candidate, 1, funding_digest)
        return _verify(candidate.with_script(0, witness).with_script(1, funding_script), verify)
