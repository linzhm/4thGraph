"""Authenticate the chain-side inputs of the ordinary signed Zone profile."""

from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "lineage_snark"),
                str(HERE.parent / "btp"), str(HERE.parents[1] / "python")]

from bsv_zone_io import check_query as _check_query
from replay_leased_zone import REGTEST_GENESIS, _policy, _view, rules_id
from wasm_session import WasmSession
from yns_fourthgraph import _fields
from yns_namespace import approved_session
from yns_lease_lineage import LeaseSourceVerifier
from yns_outpoint_observation import verify_lease_coverage


POLICY_KIND = "YNSOFFLINE"
MAX_HEIGHT = 0xffffffff
HASH256 = re.compile(r"[0-9a-f]{64}")
HASH160 = re.compile(r"[0-9a-f]{40}")


def _hash(value, pattern, field):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"invalid {field}")
    return value


def _height(value):
    if type(value) is not int or not 0 <= value <= MAX_HEIGHT:
        raise ValueError("invalid block height")
    return value


def _point(value):
    _fields("authenticated outpoint", value, ("txid", "vout"))
    return _hash(value["txid"], HASH256, "transaction ID"), _height(value["vout"])


def _wire_point(value):
    txid, vout = value
    return {"txid": txid, "vout": vout}


def _point_text(value):
    txid, vout = value
    return f"{txid}:{vout}"


def _check_apex(apex):
    _check_query(apex, POLICY_KIND)
    if len(apex.split(".")) != 2:
        raise ValueError("expected the delegated child Zone apex")


@dataclass(frozen=True)
class Authority:
    """Local result of verifying a policy leaf and its chain authority.

    Callers obtain it from a verifier below. It is not a wire format.
    """

    domain: str
    chain: str
    _namespace_root: tuple[str, int]
    _child_root: tuple[str, int]
    round_id: str
    rules: str
    _outpoint: tuple[str, int]
    _parent_outpoint: tuple[str, int]
    zone_root: str
    owner_hash160: str
    target: str
    height: int
    effective_expiry_height: int
    policy_value: str | None

    @property
    def context(self):
        return {"network": self.chain, "namespace_root": _wire_point(self._namespace_root),
                "zone": self.domain, "child_root": _wire_point(self._child_root),
                "child_round": self.round_id, "rules": self.rules, "outpoint": _wire_point(self._outpoint)}

    @property
    def control_outpoint(self):
        return _point_text(self._outpoint)

    @property
    def parent_outpoint(self):
        return _point_text(self._parent_outpoint)

    def lease_head(self):
        """Supply the delegated record verifier with this authenticated Lease."""
        return {"chain": self.chain, "target": self.target, "height": self.height,
                "root": _wire_point(self._child_root), "outpoint": _wire_point(self._outpoint),
                "round_id": self.round_id, "rules": self.rules, "zone_root": self.zone_root,
                "expiry_height": self.effective_expiry_height}


def _verified_child(apex, target, height, parent, child, owner_hash160, answer):
    if (not isinstance(parent, dict) or not isinstance(child, dict) or not isinstance(answer, dict)
            or answer.get("authority") != child):
        raise ValueError("record is not authenticated by the requested delegated child")
    for head in (parent, child):
        if head.get("target") != target or type(head.get("height")) is not int or head["height"] != height:
            raise ValueError("delegation does not bind the independently selected view")
    chain = _hash(child.get("chain"), HASH256, "child chain ID")
    if parent.get("chain") != chain:
        raise ValueError("parent and child do not share a chain")
    expiry = min(_height(parent.get("expiry_height")), _height(child.get("expiry_height")))
    if height >= expiry:
        raise ValueError("delegated authority is expired at the selected height")
    status, value = answer.get("status"), answer.get("value")
    if ((status == "record" and not isinstance(value, str)) or (status == "record_absent" and value is not None)
            or status not in ("record", "record_absent")):
        raise ValueError("expected authenticated child record membership or non-membership")
    return Authority(apex, chain, _point(parent["root"]), _point(child["root"]),
                     _hash(child.get("round_id"), HASH256, "child round"),
                     _hash(child.get("rules"), HASH256, "child rule digest"),
                     _point(child["outpoint"]), _point(parent["outpoint"]),
                     _hash(child.get("zone_root"), HASH256, "child Zone root"),
                     _hash(owner_hash160, HASH160, "child Lease owner hash"),
                     target, height, expiry, value)


def _delegated_record(config, apex, name, kind, payload, *, target, height):
    try:
        from bsv_delegated_resolution import verify_bundle
    except ModuleNotFoundError as error:
        if error.name != "bsv_delegated_resolution":
            raise
        raise ValueError("ordinary delegated authority is not available in this reference bundle") from error

    if config.permanent_flags or config.scoped_flags:
        raise ValueError("signed Zone requires the ordinary delegated Lease profile")
    _hash(target, HASH256, "independently selected target")
    _height(height)
    verified = verify_bundle(config, name, kind, payload)
    scope, parent, child = (verified.get(key) for key in ("currentness", "parent", "child"))
    if (not isinstance(scope, dict) or scope.get("target") != target or type(scope.get("height")) is not int
            or scope["height"] != height or not isinstance(parent, dict) or not isinstance(child, dict)):
        raise ValueError("no current ordinary delegation at the independently selected view")
    # The verifier derives this term from the settlement, each approved Lease
    # transition and the actual control output. The bundle cannot assert it.
    term = child.get("lease")
    owner = term.get("owner_hash160") if isinstance(term, dict) else None
    return _verified_child(apex, target, height, parent.get("head"), child.get("head"), owner,
                           verified.get("answer"))


def verify_authority(config, apex, policy_bundle, *, target, height):
    """Confirm child control and authenticate the exact apex policy key."""
    _check_apex(apex)
    return _delegated_record(config, apex, apex, POLICY_KIND, policy_bundle, target=target, height=height)


def verify_legacy_record(config, authority, name, kind, record_bundle):
    """Use ordinary records only after proving absent policy under the same authority."""
    _check_query(name, kind)
    if authority.policy_value is not None or not (name == authority.domain or name.endswith("." + authority.domain)):
        raise ValueError("legacy lookup requires child policy non-membership for this Zone")
    checked = _delegated_record(config, authority.domain, name, kind, record_bundle,
                                target=authority.target, height=authority.height)
    if (checked.context, checked.zone_root, checked.parent_outpoint, checked.owner_hash160,
            checked.effective_expiry_height) != (authority.context, authority.zone_root, authority.parent_outpoint,
                                               authority.owner_hash160, authority.effective_expiry_height):
        raise ValueError("legacy record and policy non-membership have different chain authority")
    return checked.policy_value


def _call_state(session, command, **fields):
    wire = json.dumps({"command": command, **fields}, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()
    reply = json.loads(session.call("state", command, wire))
    if reply["status"] != "ok":
        raise ValueError(reply.get("detail", "Zone WASM rejected proof"))
    return reply["value"]


def _fixed_lane(feed, target, lane, root, program, lease, rules):
    _fields("fixed-slot source lane", lane, ("root_outpoint", "lease_outpoint", "beef", "blocks"))
    if lane["root_outpoint"] != root:
        raise ValueError("fixed-slot source does not bind the approved Root")
    verifier = LeaseSourceVerifier(root_outpoint=root, program=program, lease=lease)
    verifier.advance(bytes.fromhex(lane["beef"]), feed, target=target, final_outpoint=lane["lease_outpoint"])
    verdict = verify_lease_coverage(verifier, feed, target=target, blocks=lane["blocks"])
    if verdict["status"] != "current":
        raise ValueError(f"fixed-slot Lease is {verdict['status']} at the approved view")
    state = verdict["lease"]
    return {"chain": REGTEST_GENESIS.hex(), "target": target, "height": feed.target_height(target),
            "root": root, "outpoint": state["lease_outpoint"], "round_id": state["round_id"],
            "rules": rules, "zone_root": state["zone_root"], "expiry_height": state["expiry_height"]}, state["owner_hash"]


def verify_fixed_slot_authority(config, apex, route, *, target, height):
    """Verify the fixed profile using caller-approved source and Zone policy."""
    with approved_session(config["fourthgraph"]):
        return _verify_fixed_slot_authority(config, apex, route, target=target, height=height)


def _verify_fixed_slot_authority(config, apex, route, *, target, height):
    """Regtest profile using locally approved BEEF policies and full coverage.

    The service supplies lanes and the apex policy proof. The caller supplies
    the namespace root, approved rules/WASM and the native-valid node view.
    This profile only supports the fixed pay.mo allocation fixture.
    """
    if apex != "pay.mo" or config["chain"] != REGTEST_GENESIS.hex():
        raise ValueError("expected fixed pay.mo regtest authority")
    _hash(target, HASH256, "independently selected target")
    _height(height)
    _fields("fixed-slot policy route", route, ("parent", "child", "policy"))
    checkout = Path(config["fourthgraph"])
    feed, approved_target = _view(checkout, config["view"])
    if (approved_target, feed.target_height(approved_target)) != (target, height):
        raise ValueError("fixed-slot proof does not use the selected view")
    program, lease = _policy(checkout)
    rules = rules_id(program, lease)
    if config["rules"] != rules:
        raise ValueError("fixed-slot policies differ from the locally approved rules")
    parent, _ = _fixed_lane(feed, target, route["parent"], config["root_outpoint"], program, lease, rules)
    proof = route["policy"]
    with WasmSession(config["manifest"], config["manifest_sha256"]) as wasm:
        selection = _call_state(wasm, "verify_leased_zone", parent=parent, child=None, name=apex,
                                kind=POLICY_KIND, proof=proof)
        if selection["status"] != "evidence_unavailable" or not isinstance(proof["cut"].get("value"), str):
            raise ValueError("fixed-slot parent does not delegate this child Zone")
        root = json.loads(proof["cut"]["value"])["child_root"]
        child, owner = _fixed_lane(feed, target, route["child"], root, program, lease, rules)
        answer = _call_state(wasm, "verify_leased_zone", parent=parent, child=child, name=apex,
                             kind=POLICY_KIND, proof=proof)
    return _verified_child(apex, target, height, parent, child, owner, answer)
