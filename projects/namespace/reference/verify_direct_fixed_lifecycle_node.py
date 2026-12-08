"""Mine UPDATE, TRANSFER and RENEW of the delivered direct-pay Lease on regtest."""

from argparse import ArgumentParser
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from namespace_project._fixture import _key, sign_digest
from namespace_project.direct_fixed_bid import SIGHASH, payments, script, tx
from namespace_project.direct_fixed_lease import lease_state, prepare_lease
from namespace_project.direct_fixed_source import RESERVE, TERM_FIXTURE
from verify_direct_fixed_delivery_node import confirm, exercise, zone_root
from verify_node import node


TRANSITION_FEE = 25_000
FUNDING_FEE = 1_000
RENEW_PAYMENT = 2_000
RENEW_CREDITS = 10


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


def exercise_lifecycle(rpc, address, policy, root, settled, settled_height, *, updated_zone, events):
    """Extend the delivery fixture using its public test holder and funding keys."""
    owner, owner_public, owner_hash = _key(6)
    buyer, buyer_public, buyer_hash = _key(8)
    sponsor, sponsor_public, _ = _key(7)
    funding = _fund_lifecycle(root, sponsor_public)
    funding_row = confirm(rpc, address, "fund_lifecycle", funding, (root,), events=events)
    if funding_row["fee_sats"] != FUNDING_FEE:
        raise ValueError("lifecycle funding fee differs from the approved amount")

    initial = lease_state(policy, settled.outputs[0])
    if initial.owner != owner_hash or initial.credits != TERM_FIXTURE or initial.zone == updated_zone:
        raise ValueError("delivery must bind the fixture owner, initial credits and prior Zone")
    stages = (
        ("update", owner, owner_public, owner_hash, initial.credits),
        ("transfer", owner, owner_public, buyer_hash, initial.credits),
        ("renew", buyer, buyer_public, buyer_hash, initial.credits + RENEW_CREDITS),
    )
    current = settled
    confirmed = []
    for funding_vout, (action, signer, signer_public, successor_owner, credits) in enumerate(stages):
        prepared = prepare_lease(
            policy, current.serialize(), funding.serialize(), funding_vout,
            action=action, owner=successor_owner, zone=updated_zone, credits=credits,
            owner_public_key=signer_public, min_fee_sats=TRANSITION_FEE, max_fee_sats=TRANSITION_FEE,
        )
        successor = prepared.assemble(
            lambda _parent, _candidate, _index, digest: sign_digest(signer, digest),
            lambda _parent, _candidate, _index, digest: script.push(sign_digest(sponsor, digest)),
        )
        row = confirm(rpc, address, action, successor, (current, funding), events=events)
        if rpc("gettxout", current.txid(), 0, "false") not in ("", "null"):
            raise ValueError(f"{action} did not consume the previous Lease outpoint")
        coin = json.loads(rpc("gettxout", successor.txid(), 0, "false"), parse_float=Decimal)
        if (coin["scriptPubKey"]["hex"] != successor.outputs[0].script.hex()
                or coin["value"] * 100_000_000 != RESERVE or coin["confirmations"] != 1
                or coin["bestblock"] != row["block"]):
            raise ValueError(f"{action} successor differs from the node's confirmed output")
        state = lease_state(policy, successor.outputs[0])
        if ((state.round_id, state.owner, state.zone, state.credits)
                != (initial.round_id, successor_owner, updated_zone, credits)
                or row["fee_sats"] != TRANSITION_FEE or row["height"] >= settled_height + initial.credits):
            raise ValueError(f"{action} did not produce the expected Lease transition")
        if action == "renew":
            payment = tx.Output(RENEW_PAYMENT, payments.p2pkh_lock(policy.prefix_payees[0]))
            if len(successor.outputs) != 2 or successor.outputs[1] != payment:
                raise ValueError("renewal differs from the approved credit payment")
        elif len(successor.outputs) != 1:
            raise ValueError(f"{action} produced an additional output")
        confirmed.append({
            **row, "outpoint": successor.txid() + ":0", "round_id": state.round_id.hex(),
            "owner": state.owner.hex(), "zone": state.zone.hex(), "credits": state.credits,
            "lease_expiry_height": settled_height + state.credits,
            "renewal_payment_sats": RENEW_PAYMENT if action == "renew" else 0,
        })
        current = successor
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
