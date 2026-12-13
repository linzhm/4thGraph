"""Encode a signed Zone archive hint in the pinned, unbound BTP profile."""

from dataclasses import dataclass
from hashlib import sha256
import re

from bsv_btp_message import BTP_PROFILE, MAX_CARRIER_BYTES, MAX_MESSAGE_BYTES, open_message, pack_message
from bsv_signed_zone_store import ArchiveRef, MAX_REFERENCE_BYTES
from bsv_zone_io import decode, json_bytes


NOTICE_SCHEMA = "yns.signed-archive-notice/1"
MESSAGE_SCHEMA = "yns.signed-archive-btp-message/1"
MAX_NOTICE_BYTES = MAX_REFERENCE_BYTES + 256
_OUTPOINT = re.compile(r"[0-9a-f]{64}:(0|[1-9][0-9]{0,9})")


@dataclass(frozen=True)
class ArchiveNotice:
    """A peer hint identifying exact archive bytes and their claimed Lease."""

    reference: ArchiveRef
    lease_outpoint: str

    def __post_init__(self):
        if type(self.reference) is not ArchiveRef:
            raise ValueError("expected an exact signed Zone archive reference")
        point = _OUTPOINT.fullmatch(self.lease_outpoint) if type(self.lease_outpoint) is str else None
        if point is None or int(point[1]) > 0xFFFFFFFF:
            raise ValueError("expected a canonical Lease outpoint")

    def encode(self) -> bytes:
        return json_bytes({"schema": NOTICE_SCHEMA, "lease_outpoint": self.lease_outpoint,
                           "reference": decode(self.reference.encode())})

    @classmethod
    def decode(cls, raw: bytes) -> "ArchiveNotice":
        if type(raw) is not bytes or not 0 < len(raw) <= MAX_NOTICE_BYTES:
            raise ValueError("expected a bounded signed archive notice")
        fields = decode(raw)
        if (type(fields) is not dict or set(fields) != {"schema", "lease_outpoint", "reference"}
                or fields["schema"] != NOTICE_SCHEMA):
            raise ValueError("unrecognized signed archive notice")
        notice = cls(ArchiveRef.decode(json_bytes(fields["reference"])), fields["lease_outpoint"])
        if raw != notice.encode():
            raise ValueError("signed archive notice is not canonical")
        return notice

    @property
    def notice_id(self) -> str:
        return sha256(self.encode()).hexdigest()


def carrier_message(wasm, notice: ArchiveNotice) -> bytes:
    """Wrap the notice with a pinned state WASM session for MessageBox."""
    if type(notice) is not ArchiveNotice:
        raise ValueError("expected a signed archive notice")
    return pack_message(wasm, MESSAGE_SCHEMA, notice.encode(), max_payload_bytes=MAX_NOTICE_BYTES)


def open_carrier_message(wasm, raw: bytes) -> ArchiveNotice:
    """Open canonical MessageBox plaintext; recipients verify the hint separately."""
    return ArchiveNotice.decode(open_message(wasm, MESSAGE_SCHEMA, raw, max_payload_bytes=MAX_NOTICE_BYTES))
