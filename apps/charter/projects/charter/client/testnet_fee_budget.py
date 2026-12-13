"""Derive a managed deployment budget from mined transaction sizes and a fee floor."""

from hashlib import sha256
import json

from lifecycle import integer
from managed_lifecycle import FEE_FROM_TOKEN_SATS
from testnet_rpc import fee_at_floor


MAX_SATOSHIS = 2_100_000_000_000_000
DEFAULT_MARGIN_BYTES = 1024


def sampled_fee_floor(preflight):
    if preflight["network"] != "testnet" or preflight["evidence"] != "local-node-rpc":
        raise ValueError("use fee settings from a Testnet node preflight")
    fees = preflight["node_policy"]["fees"]
    rates = [integer(fees[key], maximum=MAX_SATOSHIS) for key in
             ("relay_satoshis_per_kb", "mempool_min_satoshis_per_kb", "mining_satoshis_per_kb")
             if fees.get(key) is not None]
    if not rates or max(rates) == 0:
        raise ValueError("the node report lacks a positive fee floor; supply an explicit satoshi rate per kB")
    return max(rates)


def build_budget(report, sats_per_kb, margin_bytes):
    rate = integer(sats_per_kb, minimum=1, maximum=MAX_SATOSHIS)
    margin = integer(margin_bytes)
    profile = report["profile"]
    canonical = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    if (report["chain_inclusion"] != "isolated-regtest-confirmed"
            or profile["id"] != "demo-70-issued-proof-managed-p2pkh-budget-v1"
            or profile["approval"] != "test-only"
            or sha256(canonical).hexdigest() != report["profile_sha256"]):
        raise ValueError("use a mined managed P2PKH budgeted Demo-70 report")

    measured = report["node"]["transactions"]
    settlement = report["operator_operations"]
    names = {"first-payment", "freeze-carol", "unfreeze-carol", "restored-holder-transfer"}
    funding = [name for name in measured if name.startswith("proof-funding-")]
    old_companion = integer(profile["proof_funding_satoshis"], minimum=1, maximum=MAX_SATOSHIS)
    if not names <= settlement.keys() or len(funding) != len(settlement):
        raise ValueError("managed measurements must cover the full settlement and funding path")
    if any(measured[name]["fee_satoshis"] != old_companion + FEE_FROM_TOKEN_SATS for name in settlement):
        raise ValueError("measured settlements must use the fixed companion value and token fee")

    def minimum(name):
        size = integer(measured[name]["bytes"], minimum=1)
        return fee_at_floor(size + margin, rate)

    previous = integer(profile["previous_satoshis"], minimum=1, maximum=MAX_SATOSHIS)
    right = previous + minimum("authorized-mint")
    result = {"setup_fee_satoshis": minimum("setup"), "issuance_anchor_funding_fee_satoshis": minimum("issuance-anchor"),
              "issuance_anchor_satoshis": right + minimum("genesis-right"), "issuance_right_satoshis": right,
              "companion_funding_fee_satoshis": max(map(minimum, funding)),
              "companion_satoshis": max(1, max(map(minimum, settlement)) - FEE_FROM_TOKEN_SATS)}
    for amount in result.values():
        integer(amount, minimum=1, maximum=MAX_SATOSHIS)
    return result
