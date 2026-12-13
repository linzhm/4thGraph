"""Shared wire and WASM operations for YNS Zone evidence."""

import json
import os
from pathlib import Path
import re
import sys
import tempfile


HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "lineage_snark"), str(HERE.parents[1] / "python")]

from wasm_session import WasmSession
from yns_outpoint_observation import _reject_constant, _unique_object


MAX_ZONE_BYTES = 7 * 1024 * 1024
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
KIND = re.compile(r"[A-Z0-9]{1,24}")
DNS_KINDS = frozenset(("A", "AAAA", "CNAME"))


def check_query(name, kind):
    labels = name.split(".") if isinstance(name, str) else ()
    if (len(labels) not in (2, 3) or not all(LABEL.fullmatch(label) for label in labels)
            or not isinstance(kind, str) or not KIND.fullmatch(kind)):
        raise ValueError("expected a canonical delegated DNS query")


def check_dns_query(name, kind):
    labels = name.split(".") if isinstance(name, str) and len(name) <= 253 else ()
    if (len(labels) < 2 or not all(LABEL.fullmatch(label) for label in labels)
            or not isinstance(kind, str) or not KIND.fullmatch(kind)):
        raise ValueError("expected a canonical DNS/1 name and record type")


def dns_relative_name(domain, name, kind):
    check_dns_query(name, kind)
    if name == domain:
        return "@"
    suffix = "." + domain
    if name.endswith(suffix):
        return name[:-len(suffix)]
    raise ValueError("query does not belong to the selected DNS/1 authority")


def decode(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant,
                          parse_float=_reject_constant)
    except RecursionError as error:
        raise ValueError("Zone archive JSON is nested too deeply") from error


def json_bytes(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def wasm_state(config, command, **fields):
    request = {"command": command, **fields}
    with WasmSession(config.manifest, config.manifest_sha256) as wasm:
        reply = decode(wasm.call("state", command, json_bytes(request)))
    if not isinstance(reply, dict) or reply.get("status") != "ok":
        raise ValueError("Zone WASM rejected records or proof request")
    return reply["value"]


def record_opening_value(opening):
    """Read exact record membership or absence from either approved state ABI."""
    if type(opening) is dict:
        value = opening.get("value")
        if opening == {"status": "record_absent"}:
            return None
        if set(opening) == {"value"} and (value is None or type(value) is str):
            return value
        if set(opening) == {"status", "value"} and opening["status"] == "record" and type(value) is str:
            return value
    raise ValueError("unrecognized Zone record opening")


def read_bounded(path, limit):
    with open(path, "rb") as stream:
        raw = stream.read(limit + 1)
    if not raw or len(raw) > limit:
        raise ValueError("input is empty or exceeds the byte limit")
    return raw


def save_atomic(path, raw):
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".yns-zone-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
