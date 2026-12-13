"""Bounded external authorization for direct-pay regtest holder operations.

The caller must independently authenticate the chain view, Lease and funding
outputs. This module does not hold private keys or broadcast transactions.
"""

from hashlib import new, sha256
import importlib
import json
import os
import re
import selectors
import subprocess
from tempfile import TemporaryFile
from time import monotonic

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils


SCHEMA = "yns.direct-regtest-transfer-signing/1"
RENEWAL_SCHEMA = "yns.direct-regtest-renewal-signing/1"
MAX_TRANSACTION = 2 * 1024 * 1024
MAX_REQUEST = 8 * 1024 * 1024
MAX_REPLY = 8192
TIMEOUT = 30
SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
HEX64 = re.compile(r"[0-9a-f]{64}\Z")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("signer reply has a duplicate field")
        result[key] = value
    return result


def _callback(command, request):
    if (type(command) not in (tuple, list) or not command or len(command) > 32
            or any(type(part) is not str or not part or len(part) > 4096 or "\x00" in part for part in command)):
        raise ValueError("signer command must be a bounded argv list")
    raw = json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode() + b"\n"
    if len(raw) > MAX_REQUEST:
        raise ValueError("signing request exceeds its limit")
    with TemporaryFile() as source:
        source.write(raw)
        source.seek(0)
        with subprocess.Popen(command, stdin=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              shell=False) as process:
            try:
                deadline = monotonic() + TIMEOUT
                reply = bytearray()
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    while selector.get_map():
                        remaining = deadline - monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            raise ValueError("external signer timed out")
                        chunk = os.read(process.stdout.fileno(), MAX_REPLY + 1 - len(reply))
                        if not chunk:
                            selector.unregister(process.stdout)
                        else:
                            reply.extend(chunk)
                            if len(reply) > MAX_REPLY:
                                raise ValueError("external signer reply exceeds its limit")
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise ValueError("external signer timed out")
                try:
                    status = process.wait(timeout=remaining)
                except subprocess.TimeoutExpired as error:
                    raise ValueError("external signer timed out") from error
                if status != 0:
                    raise ValueError("external signer declined or failed")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
    try:
        return json.loads(reply.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("external signer returned invalid JSON") from error


def authorize_transfer(command, approved, candidate, previous, funding_raw, digest, owner_public_key, *, control_outpoint):
    """Review inputs and return a locally verified DER+ForkID ALL signature."""
    return _authorize(command, approved, candidate, previous, funding_raw, digest, owner_public_key,
                      control_outpoint=control_outpoint)


def authorize_renewal(command, approved, candidate, previous, funding_raw, digest, owner_public_key, *,
                      control_outpoint, renewal_credits, payment_sats, payment_script, funding_vout, fee_sats):
    """Review the exact credit increase and required payment before signing."""
    if (type(renewal_credits) is not int or not 0 < renewal_credits <= 0xffffffff
            or type(payment_sats) is not int or payment_sats <= 0
            or type(payment_script) is not bytes or not payment_script
            or type(funding_vout) is not int or funding_vout < 0
            or type(fee_sats) is not int or fee_sats <= 0):
        raise ValueError("expected approved renewal terms")
    return _authorize(command, approved, candidate, previous, funding_raw, digest, owner_public_key,
                      control_outpoint=control_outpoint,
                      renewal=(renewal_credits, payment_sats, payment_script, funding_vout, fee_sats))


def _authorize(command, approved, candidate, previous, funding_raw, digest, owner_public_key, *,
               control_outpoint, renewal=None):
    if (type(approved) is not dict or type(approved.get("view")) is not dict
            or type(approved.get("root_outpoint")) is not dict):
        raise ValueError("expected an independently approved direct chain configuration")
    view, root = approved["view"], approved["root_outpoint"]
    if (any(type(approved.get(field)) is not str or not HEX64.fullmatch(approved[field]) for field in ("chain", "rules"))
            or type(view.get("target")) is not str or not HEX64.fullmatch(view["target"])
            or type(view.get("height")) is not int or view["height"] <= 0
            or set(root) != {"txid", "vout"} or type(root["txid"]) is not str
            or not HEX64.fullmatch(root["txid"]) or type(root["vout"]) is not int
            or not 0 <= root["vout"] <= 0xffffffff):
        raise ValueError("invalid approved root, chain, rules or view")
    if (type(funding_raw) is not bytes or not 0 < len(funding_raw) <= MAX_TRANSACTION
            or type(digest) is not bytes or len(digest) != 32
            or type(owner_public_key) is not bytes or len(owner_public_key) != 33):
        raise ValueError("expected bounded funding bytes, digest and compressed owner public key")
    previous_raw, candidate_raw = previous.serialize(), candidate.serialize()
    if not 0 < len(previous_raw) <= MAX_TRANSACTION or not 0 < len(candidate_raw) <= MAX_TRANSACTION:
        raise ValueError("transaction exceeds the review limit")
    if type(candidate) is not type(previous):
        raise ValueError("candidate and predecessor transaction types differ")
    funding = type(previous).parse(funding_raw)
    if (len(candidate.inputs) != 2 or len(candidate.outputs) != (1 if renewal is None else 2) or not previous.outputs
            or any(item.script for item in candidate.inputs)):
        raise ValueError("expected an unsigned two-input owner operation with the required outputs")
    lease_input, funding_input = candidate.inputs
    expected_outpoint = f"{previous.txid()}:0"
    if (control_outpoint != expected_outpoint or lease_input.txid != previous.txid_wire() or lease_input.vout != 0
            or funding_input.txid != funding.txid_wire() or not 0 <= funding_input.vout < len(funding.outputs)
            or lease_input.outpoint() == funding_input.outpoint()):
        raise ValueError("candidate inputs do not match the approved Lease and funding transactions")
    old, new_output = previous.outputs[0], candidate.outputs[0]
    lock, successor = old.script, new_output.script
    if (len(lock) <= 132 or lock[:3] != b"\x4c\x81\x03" or lock[131] != 0xab
            or len(successor) != len(lock) or new_output.value != old.value):
        raise ValueError("candidate does not preserve the direct Lease output")
    if renewal is None:
        if successor[:35] != lock[:35] or successor[55:] != lock[55:] or successor[35:55] == lock[35:55]:
            raise ValueError("candidate does not preserve the direct Lease transfer terms")
    else:
        credits, payment_sats, payment_script, funding_vout, fee_sats = renewal
        old_credits = int.from_bytes(lock[87:91], "little")
        new_credits = old_credits + credits
        payment = candidate.outputs[1]
        if (new_credits > 0xffffffff or successor != lock[:87] + new_credits.to_bytes(4, "little") + lock[91:]
                or (payment.value, payment.script) != (payment_sats, payment_script)
                or funding_input.vout != funding_vout):
            raise ValueError("candidate does not match the direct Lease renewal credit and payment")
    try:
        public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), owner_public_key)
    except ValueError as error:
        raise ValueError("invalid owner public key") from error
    if new("ripemd160", sha256(owner_public_key).digest()).digest() != lock[35:55]:
        raise ValueError("owner public key does not control the actual Lease")
    transaction_api = importlib.import_module(type(previous).__module__)
    preimage = transaction_api.preimage_forkid(candidate, 0, old.value, lock[132:], 0x41)
    if sha256(sha256(preimage).digest()).digest() != digest:
        raise ValueError("owner signing digest differs from the reviewed transaction")
    fee = old.value + funding.outputs[funding_input.vout].value - sum(output.value for output in candidate.outputs)
    if not 0 < fee <= 2_100_000_000_000_000 or (renewal is not None and fee != fee_sats):
        raise ValueError("invalid owner operation fee")
    candidate_id = sha256(candidate_raw).hexdigest()
    request = {"schema": SCHEMA, "candidate_id": candidate_id, "unsigned_tx": candidate_raw.hex(),
               "previous_tx": previous_raw.hex(), "funding_tx": funding_raw.hex(),
               "lease_input": {"txid": previous.txid(), "vout": 0},
               "funding_input": {"txid": funding.txid(), "vout": funding_input.vout},
               "fee_sats": fee, "chain": approved["chain"], "rules": approved["rules"],
               "root_outpoint": root, "view": view, "target": view["target"], "height": view["height"],
               "owner_public_key": owner_public_key.hex(), "digest": digest.hex()}
    if renewal is not None:
        request.update(schema=RENEWAL_SCHEMA, renewal={"old_credits": old_credits, "new_credits": new_credits,
                       "payment_sats": payment_sats, "payment_script": payment_script.hex()})
    reply = _callback(command, request)
    if type(reply) is not dict or set(reply) != {"candidate_id", "signature"} or reply["candidate_id"] != candidate_id:
        raise ValueError("signer reply does not match the reviewed candidate")
    encoded = reply["signature"]
    if type(encoded) is not str or not re.fullmatch(r"[0-9a-f]{18,146}", encoded) or len(encoded) % 2:
        raise ValueError("expected a canonical lowercase signature")
    signature = bytes.fromhex(encoded)
    if signature[-1] != 0x41:
        raise ValueError("signature must use ForkID ALL")
    try:
        r, s = utils.decode_dss_signature(signature[:-1])
        if (utils.encode_dss_signature(r, s) != signature[:-1] or not 0 < r < SECP256K1_ORDER
                or not 0 < s <= SECP256K1_ORDER // 2):
            raise ValueError("signature is not canonical low-S DER")
        public.verify(signature[:-1], digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
    except (InvalidSignature, ValueError) as error:
        raise ValueError("owner signature does not verify for the reviewed candidate") from error
    return signature
