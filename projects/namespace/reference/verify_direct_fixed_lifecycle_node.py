"""Mine UPDATE, TRANSFER and RENEW of the delivered direct-pay Lease on regtest."""

from argparse import ArgumentParser
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from namespace_project._fixture import _key, sign_digest
from namespace_project.direct_fixed_bid import SIGHASH, payments, script, tx
from namespace_project.direct_fixed_lease import RENEWAL_CREDITS as RENEW_CREDITS, RENEWAL_PRICE as RENEW_PAYMENT
from namespace_project.direct_fixed_lease import lease_state, prepare_lease
from namespace_project.direct_fixed_source import RESERVE, TERM_FIXTURE
from verify_direct_fixed_delivery_node import confirm, exercise, sign_sponsor, zone_root
from verify_node import node


TRANSITION_FEE = 25_000
FUNDING_FEE = 1_000


def _fund_lifecycle(root, sponsor_public):
    miner, miner_public, miner_hash = _key(1)
    vout = len(root.outputs) - 1
    consumed = root.outputs[vout]
    funding_script = payments.p2pk_lock(sponsor_public)
    outputs = (
        tx.Output(TRANSITION_FEE, funding_script),
        tx.Output(TRANSITION_FEE, funding_script),
        tx.Output(TRANSITION_FEE + RENEW_PAYMENT, funding_script),
    )
    change = consumed.value - sum(output.value for output in outputs) - FUNDING_FEE
    unsigned = tx.Transaction((tx.Input(root.txid_wire(), vout),),
                              outputs + (tx.Output(change, payments.p2pkh_lock(miner_hash)),))
    digest = tx.hash256(tx.preimage_forkid(unsigned, 0, consumed.value, consumed.script, SIGHASH))
    return unsigned.with_script(0, script.push(sign_digest(miner, digest)) + script.push(miner_public))


def confirm_transition(rpc, address, policy, previous, funding, funding_vout, *,
                       action, signer, settlement_height, events, prefix="", owner=None, zone=None,
                       owner_signer=None, wasm_lease=None, expected_tip=None):
    """Sign and mine one fixture owner transition, then check both node UTXO states."""
    if expected_tip is not None and rpc("getbestblockhash") != expected_tip:
        raise ValueError("the approved tip changed before preparing the Lease transition")
    old = lease_state(policy, previous.outputs[0])
    owner = old.owner if owner is None else owner
    zone = old.zone if zone is None else zone
    credits = old.credits + (RENEW_CREDITS if action == "renew" else 0)
    key, public, _ = signer
    prepare = prepare_lease if wasm_lease is None else wasm_lease.prepare_lease
    prepared = prepare(
        policy, previous.serialize(), funding.serialize(), funding_vout,
        action=action, owner=owner, zone=zone, credits=credits,
        owner_public_key=public, min_fee_sats=TRANSITION_FEE, max_fee_sats=TRANSITION_FEE,
    )
    if owner_signer is None:
        def owner_signer(_parent, _candidate, _index, digest):
            return sign_digest(key, digest)

    successor = prepared.assemble(owner_signer, sign_sponsor)
    if expected_tip is not None and rpc("getbestblockhash") != expected_tip:
        raise ValueError("the approved tip changed before broadcasting the Lease transition")
    row = confirm(rpc, address, prefix + action, successor, (previous, funding), events=events)
    if rpc("gettxout", previous.txid(), 0, "false") not in ("", "null"):
        raise ValueError(f"{action} did not consume the previous Lease outpoint")
    coin = json.loads(rpc("gettxout", successor.txid(), 0, "false"), parse_float=Decimal)
    if (coin["scriptPubKey"]["hex"] != successor.outputs[0].script.hex()
            or coin["value"] * 100_000_000 != RESERVE or coin["confirmations"] != 1
            or coin["bestblock"] != row["block"]):
        raise ValueError(f"{action} successor differs from the node's confirmed output")
    state = lease_state(policy, successor.outputs[0])
    if ((state.round_id, state.owner, state.zone, state.credits) != (old.round_id, owner, zone, credits)
            or row["fee_sats"] != TRANSITION_FEE or row["height"] >= settlement_height + old.credits):
        raise ValueError(f"{action} did not produce the expected Lease transition")
    if action == "renew":
        payment = tx.Output(RENEW_PAYMENT, payments.p2pkh_lock(policy.prefix_payees[0]))
        if len(successor.outputs) != 2 or successor.outputs[1] != payment:
            raise ValueError("renewal differs from the approved credit payment")
    elif len(successor.outputs) != 1:
        raise ValueError(f"{action} produced an additional output")
    receipt = {
        **row, "outpoint": successor.txid() + ":0", "round_id": state.round_id.hex(),
        "owner": state.owner.hex(), "zone": state.zone.hex(), "credits": state.credits,
        "lease_expiry_height": settlement_height + state.credits,
        "renewal_payment_sats": RENEW_PAYMENT if action == "renew" else 0,
    }
    if wasm_lease is not None:
        receipt["wasm_lease"] = {"manifest_sha256": wasm_lease.host.digest,
                                 "module_sha256": wasm_lease.host.package["module"]["sha256"]}
    return successor, receipt


def exercise_lifecycle(rpc, address, policy, root, settled, settled_height, *, updated_zone, events):
    """Extend the delivery fixture using its public test holder and funding keys."""
    owner, buyer = _key(6), _key(8)
    funding = _fund_lifecycle(root, _key(7)[1])
    funding_row = confirm(rpc, address, "fund_lifecycle", funding, (root,), events=events)
    if funding_row["fee_sats"] != FUNDING_FEE:
        raise ValueError("lifecycle funding fee differs from the approved amount")

    initial = lease_state(policy, settled.outputs[0])
    if initial.owner != owner[2] or initial.credits != TERM_FIXTURE or initial.zone == updated_zone:
        raise ValueError("delivery must bind the fixture owner, initial credits and prior Zone")
    current = settled
    confirmed = []
    for funding_vout, (action, signer) in enumerate((("update", owner), ("transfer", owner), ("renew", buyer))):
        current, row = confirm_transition(
            rpc, address, policy, current, funding, funding_vout, action=action, signer=signer,
            settlement_height=settled_height, events=events,
            owner=buyer[2] if action == "transfer" else None, zone=updated_zone if action == "update" else None,
        )
        confirmed.append(row)
    return {"funding": funding_row, "settlement_height": settled_height, "confirmed": confirmed,
            "selected_tip": {"target": confirmed[-1]["block"], "height": confirmed[-1]["height"]}}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--winner-zone-root", type=zone_root, help="commit the winner's supplied initial Zone root")
    parser.add_argument("--updated-zone-root", type=zone_root, help="commit the holder's supplied replacement Zone root")
    parser.add_argument("--export-evidence", type=Path, help="write confirmed successor evidence to a new file")
    parser.add_argument("--export-view", type=Path, help="write the node view separately to a new file")
    args = parser.parse_args()
    if args.export_view is not None and (args.export_evidence is None
                                        or args.export_view.resolve() == args.export_evidence.resolve()):
        parser.error("--export-view requires a separate --export-evidence path")
    for output in (args.export_evidence, args.export_view):
        if output is not None and (output.exists() or not output.parent.is_dir()):
            parser.error("export requires a new file in an existing directory")
    updated_zone = args.updated_zone_root or sha256(b"fixed-delivery-updated-zone").digest()

    def on_delivery(rpc, address, policy, root, settled, settled_height, *, events):
        return exercise_lifecycle(rpc, address, policy, root, settled, settled_height,
                                  updated_zone=updated_zone, events=events)

    with TemporaryDirectory(prefix="namespace-lifecycle-node-") as directory:
        with node(Path(directory).resolve()) as (rpc, version):
            report = exercise(rpc, version, winner_zone_root=args.winner_zone_root, on_delivery=on_delivery,
                              evidence=args.export_evidence, view_out=args.export_view)
            print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
