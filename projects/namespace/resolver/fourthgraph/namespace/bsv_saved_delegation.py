"""Offline historical read only. No authority cache, signing or network."""

from bsv_direct_lookup import _failure, _is_delegated, direct_signed_authority, direct_verify
from bsv_direct_delegation import DELEGATED_LOOKUP_SCHEMA


def read_saved(wasm, selected, name, kind, route, packet, *, time_low, time_high):
    """selected is local approved chain_config, never taken from either packet.

    Use the existing full direct route. Its worker verifies both Lease histories,
    BEEF and full block coverage before deriving a signed child authority.
    No historical answer establishes freshness or advances a live watermark.
    """
    view = selected.get("view") if isinstance(selected, dict) else None
    if not isinstance(view, dict) or not view.get("target") or type(view.get("height")) is not int:
        return {"status": "evidence_unavailable"}
    unavailable = _failure(view)
    if not _is_delegated(route) or not isinstance(packet, dict):
        return unavailable
    lane = route["delegation"]
    if (type(lane) is not dict or lane.get("schema") != DELEGATED_LOOKUP_SCHEMA
            or lane.get("target") != view["target"] or not lane.get("beef_b64")
            or not lane.get("blocks") or set(packet) != {"authorization", "snapshot", "proof"}
            or any(value is None for value in packet.values())):
        return unavailable
    try:
        result = direct_verify(wasm, selected, name, kind, route)
        if result["status"] != "signed":
            return unavailable
        from bsv_offchain_resolution import _check_historical_packet, _historical_result
        authority = direct_signed_authority(result)
        answer = _check_historical_packet(wasm, authority, name, kind, packet,
                                          time_low=time_low, time_high=time_high)
        return _historical_result(answer)
    except (ImportError, ValueError, KeyError, TypeError, OSError, RuntimeError):
        return unavailable
