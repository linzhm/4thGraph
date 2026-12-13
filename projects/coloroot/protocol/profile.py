"""Load a locally approved Coloroot settlement profile."""

from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.transaction import Outpoint

from .token import BATCH_SLOTS, BatchSettlementPolicy, SettlementPolicy, script_code


Policy = SettlementPolicy | BatchSettlementPolicy


def parse_outpoint(text: str) -> Outpoint:
    txid, separator, vout = text.partition(":")
    if len(txid) != 64 or not separator or not vout.isdecimal() or not 0 <= int(vout) < 2**32:
        raise ValueError("expected txid:vout")
    return Outpoint(bytes.fromhex(txid)[::-1], int(vout))


def policy_script_code(policy: Policy) -> bytes:
    return script_code(batched=True) if isinstance(policy, BatchSettlementPolicy) else script_code()


def parse_policy(raw: bytes) -> Policy:
    profile = json.loads(raw)
    anchor = parse_outpoint(profile["issuance_anchor"])
    rule_id = bytes.fromhex(profile["policy_sha256"])
    lock_hash = bytes.fromhex(profile["companion_script_field_sha256"])
    if "verifier_funding_txid" in profile or "verifier_slots" in profile:
        funding_txid = profile["verifier_funding_txid"]
        slots = profile["verifier_slots"]
        if type(funding_txid) is not str or len(funding_txid) != 64 or type(slots) is not int or slots != BATCH_SLOTS:
            raise ValueError("invalid approved ColorRoot proof companion batch")
        policy = BatchSettlementPolicy(anchor, rule_id, bytes.fromhex(funding_txid)[::-1], lock_hash)
    else:
        policy = SettlementPolicy(anchor, rule_id, lock_hash)
    policy.identity()
    if sha256(policy_script_code(policy)).hexdigest() != profile["token_script_code_sha256"]:
        raise ValueError("local contract build differs from the approved ColorRoot profile")
    return policy


def load_policy(path: Path) -> Policy:
    return parse_policy(path.read_bytes())
