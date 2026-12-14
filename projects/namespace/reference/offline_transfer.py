"""v8 isolated role-03 direct transfer. No sale, one paid occupancy term."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

from namespace_project.direct_fixed_lease import lease_state, prepare_lease, tx
from namespace_project.direct_fixed_source import compile_profile, load_deploy
from offline_sale_cli import read_tx

HERE = Path(__file__).resolve().parent
PROFILE = HERE.parent / "contract/direct-fixed/cases.transfer-five-v8.json"


def prepare(builder, policy, lease, funding, index, public, recipient, fee):
    old = lease_state(policy, lease.outputs[0])
    if not policy.transfer_occupancy or recipient == bytes(20):
        raise ValueError("expected a v8 transfer and nonzero recipient")
    return builder(policy, lease.serialize(), funding.serialize(), index, action="transfer",
                   owner=recipient, owner_public_key=public, zone=old.zone,
                   credits=old.credits + policy.renewal_credits, min_fee_sats=fee, max_fee_sats=fee)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("lease", "funding", "funding-vout", "public-key", "recipient-hash", "fee-sats"):
        parser.add_argument("--"+option, required=True, type=Path if option in ("lease", "funding")
                            else int if option in ("funding-vout", "fee-sats") else str)
    args = parser.parse_args(argv)
    try:
        policy = compile_profile(load_deploy(PROFILE))
        lease, funds = read_tx(args.lease), read_tx(args.funding)
        prepared = prepare(prepare_lease, policy, lease, funds, args.funding_vout,
                           bytes.fromhex(args.public_key), bytes.fromhex(args.recipient_hash), args.fee_sats)
        raw = prepared.transaction.serialize()
        new = lease_state(policy, prepared.transaction.outputs[0])
        print(json.dumps(dict(action="transfer", profile=policy.deploy_digest.hex(), unsigned_tx=raw.hex(),
                              candidate_id=sha256(raw).hexdigest(), previous_tx=lease.serialize().hex(),
                              funding_tx=funds.serialize().hex(), public_key=args.public_key,
                              intent_hex=prepared._intent[:-33].hex(), digest=prepared.owner_digest.hex(),
                              funding_digest=prepared.funding_digest.hex(), sighash=65, fee_sats=prepared.fee_sats,
                              credits=new.credits, origin=new.round_id.hex(), recipient=new.owner.hex(),
                              price_sats=0, sale_shares=[], occupancy_sats=policy.transfer_occupancy,
                              payees=[p.hex() for p in policy.prefix_payees[:5]], chain_verified=False,
                              currentness="unknown", prefix_eligibility="fixed_fixture")))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


def exercise(policy, holder, lease, funding, live, advance):
    from namespace_project._fixture import _key, sign_digest
    from offline_buyout import fixture_spend
    from offline_five import verify_input, vm
    sender, recipient = _key(2), _key(4)
    old = lease_state(policy, lease.outputs[0])
    prepared = prepare(holder.prepare_lease, policy, lease, funding, 6, sender[1], recipient[2], 5000)
    signed = prepared.assemble(lambda *args: sign_digest(sender[0], args[-1]),
                               lambda *args: b"\x00").with_script(1, b"")
    verify_input(signed, lease.outputs[0], policy.lease_code, signed.inputs[0].script)
    advance(live, signed)
    state = lease_state(policy, signed.outputs[0])
    if state != replace(old, owner=recipient[2], credits=old.credits+52500):
        raise ValueError("transfer changed identity, zone or term")
    candidate = prepared.transaction
    first, *slots = candidate.outputs
    if [o.value for o in slots] != [400]*5:
        raise ValueError("wrong occupancy distribution")
    intent = b"\x01" + first.script[35:91]
    rejected = []

    def reject(reason, outputs, key=sender, fields=intent, prev=lease, rules=policy):
        try:
            fixture_spend(rules, prev, replace(candidate, outputs=tuple(outputs),
                          inputs=(tx.Input(prev.txid_wire(), 0), candidate.inputs[1])), key, fields)
        except vm.ScriptError:
            rejected.append(reason)
            return
        raise ValueError("accepted " + reason)

    reject("wrong_owner", candidate.outputs, recipient)
    reject("short_occupancy", [first, replace(slots[0], value=399), *slots[1:]])
    reject("redirected_occupancy", [first, slots[1], slots[0], *slots[2:]])
    reject("duplicate_lease", [first, first, *slots])
    renamed = first.script[:3] + bytes([first.script[3] ^ 1]) + first.script[4:]
    reject("wrong_round", [replace(first, script=renamed), *slots])
    stale = first.script[:87] + old.credits.to_bytes(4, "little") + first.script[91:]
    reject("no_extension", [replace(first, script=stale), *slots], fields=b"\x01"+stale[35:91])
    legacy = compile_profile(load_deploy(PROFILE.with_name("cases.market-five-v7.json")))
    prior = read_tx(HERE / "fixtures/market-v7-delivery.hex")
    receipt = json.loads((HERE.parent / "docs/offline-market-five-v7.json").read_bytes())
    if prior.txid() != receipt["buyout"]["delivery"]:
        raise ValueError("wrong v7 delivery")
    prior_old = lease_state(legacy, prior.outputs[0])
    prior_fields = recipient[2] + prior_old.zone + (prior_old.credits+52500).to_bytes(4, "little")
    original = prior.outputs[0]
    prior_next = replace(original, script=original.script[:35]+prior_fields+original.script[91:])
    reject("v7_has_no_transfer", [prior_next, *slots], fields=b"\x01"+prior_fields, prev=prior, rules=legacy)
    return signed, state, dict(unsigned_id=sha256(candidate.serialize()).hexdigest(), source=lease.txid(), transfer=signed.txid(), origin=state.round_id.hex(),
                               sender=old.owner.hex(), recipient=state.owner.hex(), credits_before=old.credits,
                               credits_after=state.credits, price_sats=0, sale_shares=[], occupancy_sats=[400]*5,
                               fee_sats=prepared.fee_sats, rejected=rejected, v7_source=prior.txid())
