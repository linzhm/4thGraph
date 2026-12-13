"""Canonical signed authorization and Zone snapshots for YNSOFFLINE v1.

The resolver supplies the authenticated policy, owner HASH160, and current
control context. This module does not authenticate those chain inputs. Policy
commits one publisher and the exact authorization terms before the transaction
ID exists. The holder's completed authorization binds that ID afterward.
"""

from hashlib import new as new_hash, sha256
import json
from math import floor, isfinite
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils


PROFILE = "signed-zone-v1"
# Signed JSON numbers must round-trip through common JSON number decoders.
MAX_INTEGER = 2**53 - 1
MAX_U32 = 2**32 - 1
SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
RECORD_TYPES = frozenset(("A", "AAAA", "CAA", "CNAME", "HTTPS", "MX", "PTR", "SRV", "SVCB", "TXT"))
POLICY_FIELDS = ("profile", "agent_pubkey", "not_before", "policy_not_after",
                 "max_record_lifetime", "max_advertised_ttl", "record_types")
CONTEXT_FIELDS = ("network", "namespace_root", "zone", "child_root", "child_round", "rules", "outpoint")
CERTIFICATE_FIELDS = ("profile", "context", "policy_digest", "owner_pubkey")
SNAPSHOT_FIELDS = ("profile", "authorization_digest", "zone_root", "sequence", "not_before", "not_after", "ttl")
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
HEX = re.compile(r"[0-9a-f]+")


class SignedZoneTimeError(ValueError):
    """The time interval cannot establish validity for the signed snapshot."""

    def __init__(self, status):
        self.status = status
        super().__init__(status)


def canonical(value):
    """Compact ASCII JSON with sorted keys, used for this bounded profile."""
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _fields(value, expected, label):
    if type(value) is not dict or set(value) != set(expected):
        raise ValueError(f"invalid {label} fields")


def _uint(value, label, *, minimum=0, maximum=MAX_INTEGER):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"invalid {label}")
    return value


def _hex(value, length, label):
    if type(value) is not str or len(value) != length * 2 or HEX.fullmatch(value) is None:
        raise ValueError(f"invalid {label}")
    return bytes.fromhex(value)


def _decoded_public_key(value, label):
    encoded = _hex(value, 33, label)
    if encoded[0] not in (2, 3):
        raise ValueError(f"invalid compressed {label}")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), encoded)


def compressed_public_key(key):
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256K1):
        raise ValueError("expected a secp256k1 signing key")
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint).hex()


def public_key_hash160(public_key):
    """Compute the Lease owner hash for a compressed public key."""
    return new_hash("ripemd160", sha256(_hex(public_key, 33, "owner public key")).digest()).hexdigest()


def _validate_policy(policy):
    _fields(policy, POLICY_FIELDS, "YNSOFFLINE policy")
    if policy["profile"] != PROFILE:
        raise ValueError("unsupported YNSOFFLINE profile")
    _decoded_public_key(policy["agent_pubkey"], "agent public key")
    before = _uint(policy["not_before"], "policy start")
    _uint(policy["policy_not_after"], "policy absolute expiry", minimum=before + 1)
    _uint(policy["max_record_lifetime"], "maximum snapshot lifetime", minimum=1, maximum=MAX_U32)
    _uint(policy["max_advertised_ttl"], "maximum advertised TTL", maximum=MAX_U32)
    kinds = policy["record_types"]
    if (type(kinds) is not list or not kinds or len(kinds) > len(RECORD_TYPES)
            or any(type(kind) is not str or kind not in RECORD_TYPES for kind in kinds)
            or kinds != sorted(set(kinds))):
        raise ValueError("invalid or reserved record types in YNSOFFLINE policy")
    return policy


def make_policy(*, agent_pubkey, not_before, policy_not_after, max_record_lifetime, max_advertised_ttl, record_types):
    """Create the value of the authenticated apex YNSOFFLINE record."""
    policy = {"profile": PROFILE, "agent_pubkey": agent_pubkey, "not_before": not_before,
              "policy_not_after": policy_not_after, "max_record_lifetime": max_record_lifetime,
              "max_advertised_ttl": max_advertised_ttl, "record_types": record_types}
    return canonical(_validate_policy(policy)).decode("ascii")


def parse_policy(value):
    if type(value) is not str or not value.isascii() or len(value) > 1024:
        raise ValueError("invalid YNSOFFLINE policy encoding")
    try:
        policy = _validate_policy(json.loads(value))
    except json.JSONDecodeError as error:
        raise ValueError("invalid YNSOFFLINE policy JSON") from error
    # Comparison to the validated canonical representation also refuses duplicate keys.
    if canonical(policy).decode("ascii") != value:
        raise ValueError("noncanonical YNSOFFLINE policy")
    return policy


def _context(value):
    _fields(value, CONTEXT_FIELDS, "control context")
    for field in ("network", "child_round", "rules"):
        _hex(value[field], 32, field)
    for field in ("namespace_root", "child_root", "outpoint"):
        outpoint = value[field]
        _fields(outpoint, ("txid", "vout"), field)
        _hex(outpoint["txid"], 32, f"{field} transaction ID")
        _uint(outpoint["vout"], f"{field} output index", maximum=MAX_U32)
    zone = value["zone"]
    if type(zone) is not str or len(zone) > 253 or not all(LABEL.fullmatch(label) for label in zone.split(".")):
        raise ValueError("invalid canonical Zone name")
    return json.loads(canonical(value))


def _message(domain, body):
    return b"YNS/signed-zone/v1/" + domain + b"\x00" + canonical(body)


def _digest(domain, body):
    return sha256(_message(domain, body)).hexdigest()


def _sign(domain, body, key):
    compressed_public_key(key)
    der = key.sign(_message(domain, body), ec.ECDSA(hashes.SHA256()))
    r, s = utils.decode_dss_signature(der)
    return {"body": body, "signature": utils.encode_dss_signature(r, min(s, SECP256K1_ORDER - s)).hex()}


def _signed_fields(value, fields, label):
    _fields(value, ("body", "signature"), f"signed {label}")
    _fields(value["body"], fields, label)
    return value["body"]


def _verify(domain, signed, public_key):
    signature = signed["signature"]
    if type(signature) is not str or not 16 <= len(signature) <= 144 or len(signature) % 2:
        raise ValueError("invalid signature encoding")
    der = _hex(signature, len(signature) // 2, "signature")
    r, s = utils.decode_dss_signature(der)
    if not 0 < r < SECP256K1_ORDER or not 0 < s <= SECP256K1_ORDER // 2:
        raise ValueError("noncanonical secp256k1 signature")
    try:
        public_key.verify(der, _message(domain, signed["body"]), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature as error:
        raise ValueError(f"invalid {domain.decode('ascii')} signature") from error


def _certificate_body(policy, context, owner_pubkey):
    return {"profile": PROFILE, "context": _context(context), "policy_digest": _digest(b"policy", policy),
            "owner_pubkey": owner_pubkey}


def sign_authorization(policy_value, context, owner_key):
    """Authorize the exact policy for this finalized control outpoint."""
    body = _certificate_body(parse_policy(policy_value), context, compressed_public_key(owner_key))
    return _sign(b"authorization", body, owner_key)


def _snapshot_fields(body):
    _hex(body["authorization_digest"], 32, "authorization digest")
    _hex(body["zone_root"], 32, "snapshot Zone root")
    _uint(body["sequence"], "snapshot sequence", minimum=1)
    before = _uint(body["not_before"], "snapshot start")
    _uint(body["not_after"], "snapshot expiry", minimum=before + 1)
    _uint(body["ttl"], "snapshot TTL", maximum=MAX_U32)
    if body["profile"] != PROFILE:
        raise ValueError("unsupported snapshot profile")


def _snapshot_body(authorization_digest, *, zone_root, sequence, not_before, not_after, ttl):
    body = {"profile": PROFILE, "authorization_digest": authorization_digest,
            "zone_root": zone_root, "sequence": sequence, "not_before": not_before, "not_after": not_after,
            "ttl": ttl}
    _snapshot_fields(body)
    return body


def sign_snapshot(authorization, *, zone_root, sequence, not_before, not_after, ttl, agent_key):
    """Sign one immutable Zone root, bound to authorization semantics."""
    cert_body = _signed_fields(authorization, CERTIFICATE_FIELDS, "authorization")
    body = _snapshot_body(_digest(b"authorization", cert_body), zone_root=zone_root, sequence=sequence,
                          not_before=not_before, not_after=not_after, ttl=ttl)
    return _sign(b"snapshot", body, agent_key)


def validate_time_interval(low, high):
    """Check the shape and order of caller-supplied UTC bounds."""
    for value in (low, high):
        if type(value) not in (int, float) or not 0 <= value <= MAX_INTEGER or not isfinite(value):
            raise SignedZoneTimeError("time_uncertain")
    if low > high:
        raise SignedZoneTimeError("time_uncertain")


def _time_bounds(low, high, before, expiry):
    validate_time_interval(low, high)
    if low >= expiry:
        raise SignedZoneTimeError("expired")
    if high < before:
        raise SignedZoneTimeError("not_yet_valid")
    if low < before or high >= expiry:
        raise SignedZoneTimeError("time_uncertain")


def _verify_authorization(policy, context, owner_hash160, authorization):
    cert = _signed_fields(authorization, CERTIFICATE_FIELDS, "authorization")
    owner_key = _decoded_public_key(cert["owner_pubkey"], "owner public key")
    _hex(owner_hash160, 20, "authenticated holder HASH160")
    if public_key_hash160(cert["owner_pubkey"]) != owner_hash160:
        raise ValueError("authorization signer is not the authenticated holder")
    expected_cert = _certificate_body(policy, context, cert["owner_pubkey"])
    # Canonical bytes preserve types (e.g. a Boolean is not an output index).
    if canonical(cert) != canonical(expected_cert):
        raise ValueError("authorization does not match the authenticated policy and control outpoint")
    _verify(b"authorization", authorization, owner_key)
    return {"authorization_digest": _digest(b"authorization", expected_cert),
            "scope": _digest(b"stream", expected_cert)}


def verify_authorization(policy_value, context, owner_hash160, authorization):
    """Verify the holder signature against a caller-authenticated control context."""
    return _verify_authorization(parse_policy(policy_value), context, owner_hash160, authorization)


def verify_signed_zone(policy_value, context, owner_hash160, authorization, snapshot, *, time_low, time_high, kind):
    """Verify signatures, exact policy and outpoint, and the trusted UTC interval.

    The returned digests identify unsigned canonical content. Re-signing the
    same statement cannot cause a conflict or reset a stream's sequence.
    """
    policy = parse_policy(policy_value)
    if type(kind) is not str or kind not in policy["record_types"]:
        raise ValueError("record type is outside the authenticated policy")
    grant = _verify_authorization(policy, context, owner_hash160, authorization)

    signed_body = _signed_fields(snapshot, SNAPSHOT_FIELDS, "snapshot")
    _snapshot_fields(signed_body)
    if signed_body["authorization_digest"] != grant["authorization_digest"]:
        raise ValueError("snapshot authorization digest mismatch")
    not_before, not_after, ttl = (signed_body[field] for field in ("not_before", "not_after", "ttl"))
    if (not_before < policy["not_before"] or not_after > policy["policy_not_after"]
            or not_after - not_before > policy["max_record_lifetime"] or ttl > policy["max_advertised_ttl"]):
        raise ValueError("snapshot exceeds its authenticated lifetime or TTL policy")
    _verify(b"snapshot", snapshot, _decoded_public_key(policy["agent_pubkey"], "agent public key"))
    _time_bounds(time_low, time_high, not_before, not_after)
    return {"authorization_digest": grant["authorization_digest"], "snapshot_digest": _digest(b"snapshot", signed_body),
            "zone_root": signed_body["zone_root"], "sequence": signed_body["sequence"],
            "not_before": not_before, "not_after": not_after, "ttl": min(ttl, floor(not_after - time_high)),
            "scope": grant["scope"]}
