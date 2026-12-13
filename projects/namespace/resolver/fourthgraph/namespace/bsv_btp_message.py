"""Carry exact application bytes through the pinned unbound BTP WASM profile."""

import re

from bsv_zone_io import decode, json_bytes


BTP_PROFILE = "yns.btp-unbound/1"
MAX_CARRIER_BYTES = 4096
MAX_MESSAGE_BYTES = 2 * MAX_CARRIER_BYTES + 128
_HEX = re.compile(r"[0-9a-f]+")

# This synthetic transaction only frames a message. No application may
# interpret it as the transaction confirmed on chain.
_CARRIER_TXCLEAN = (
    "01000000"  # Version
    "01"  # Input count
    + "00" * 32  # Null previous transaction hash
    + "ffffffff00ffffffff"  # Null index, empty script, final sequence
    "01"  # Output count
    "0000000000000000016a"  # Zero satoshis, OP_RETURN
    "00000000"  # Locktime
)


def _hex_bytes(value, limit):
    if (type(value) is not str or not 0 < len(value) <= 2 * limit or len(value) % 2
            or _HEX.fullmatch(value) is None):
        raise ValueError("expected bounded canonical lowercase BTP hexadecimal")
    return bytes.fromhex(value)


def _btp_call(wasm, command, **fields):
    packet = json_bytes({"command": command, "profile": BTP_PROFILE, **fields})
    reply = decode(wasm.call("state", command, packet))
    result = reply.get("value") if type(reply) is dict and reply.get("status") == "ok" else None
    if (type(result) is not dict or result.get("profile") != BTP_PROFILE
            or result.get("output_indices") != [] or result.get("txclean") != _CARRIER_TXCLEAN):
        raise ValueError("unrecognized unbound BTP message carrier")
    return result


def pack_message(wasm, schema, payload, *, max_payload_bytes):
    """Wrap a bounded, encoded application message for the transport."""
    if type(payload) is not bytes or not 0 < len(payload) <= max_payload_bytes:
        raise ValueError("BTP message payload exceeds its byte limit")
    encoded = payload.hex()
    result = _btp_call(wasm, "wrap_update_btp", txclean=_CARRIER_TXCLEAN, payload=encoded)
    if result.get("payload") != encoded:
        raise ValueError("BTP carrier did not preserve the payload")
    carrier = _hex_bytes(result.get("txfull"), MAX_CARRIER_BYTES)
    return json_bytes({"schema": schema, "carrier": carrier.hex()})


def open_message(wasm, schema, raw, *, max_payload_bytes):
    """Recover opaque application bytes from exact transport plaintext."""
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_MESSAGE_BYTES:
        raise ValueError("expected a bounded BTP message")
    message = decode(raw)
    if (type(message) is not dict or set(message) != {"schema", "carrier"} or message["schema"] != schema
            or raw != json_bytes({"schema": schema, "carrier": message["carrier"]})):
        raise ValueError("unrecognized BTP message")
    carrier = _hex_bytes(message["carrier"], MAX_CARRIER_BYTES)
    result = _btp_call(wasm, "unwrap_update_btp", txfull=carrier.hex())
    if result.get("txfull") != message["carrier"]:
        raise ValueError("BTP decoder did not preserve the carrier bytes")
    return _hex_bytes(result.get("payload"), max_payload_bytes)
