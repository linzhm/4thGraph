"""Prepare one unsigned claim against the locally pinned synthetic v10 snapshot."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from namespace_project.direct_fixed_lease import lease_state
from namespace_project.direct_fixed_source import compile_profile, load_deploy
from namespace_project.single_claim import prepare, identity, material, tx
from offline_five import verify_input, vm
from offline_sale_cli import read_tx
from claim_lineage import read_history, rules, verify_lineage
from ecdsa import BadSignatureError, MalformedPointError

HERE = Path(__file__).resolve().parent
CONFIG = HERE.parent / "contract/direct-fixed/cases.named-five-v10.json"
RECEIPT = HERE.parent / "docs/offline-claim-v10.json"


def check_snapshot(receipt, policy, lease, sale):
    # This is an exact test-vector comparison. Never accept a peer's view.
    if ([sale.txid(), 7] != receipt["share"] or [lease.txid(), 0] != receipt["current_lease"]):
        raise ValueError("not the pinned fixture outpoints")
    state = lease_state(policy, lease.outputs[0])
    domain, name, origin = identity(lease.outputs[0])
    if (domain.hex(), name.decode(), origin.hex()) != (receipt["domain"], receipt["terminal"], receipt["round"]):
        raise ValueError("wrong pinned terminal")
    if not receipt["delivery_height"] <= receipt["snapshot_height"] < receipt["delivery_height"] + state.credits:
        raise ValueError("outside assumed fixture term")
    return state


def inspect_lease(argv):
    parser = argparse.ArgumentParser(description="Read a v10 identity without asserting provenance")
    parser.add_argument("--lease", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        previous = read_tx(args.lease)
        domain, name, origin = identity(previous.outputs[0])
        policy = compile_profile(load_deploy(CONFIG), terminal=name)
        state = lease_state(policy, previous.outputs[0])
        print(json.dumps(dict(outpoint=[previous.txid(), 0], terminal=name.decode(),
                              domain=domain.hex(), origin=origin.hex(), owner=state.owner.hex(),
                              zone=state.zone.hex(), credits=state.credits, provenance_verified=False,
                              currentness="unknown")))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, help="raw fixture history, defaults to history.hex beside Lease")
    for field in ("lease", "sale", "funding"):
        parser.add_argument("--"+field, required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        lease, sale, funds = map(read_tx, (args.lease, args.sale, args.funding))
        policies, path = rules()
        policy = policies["money"]
        raw = prepare(policies, lease, sale, funds)
        history = read_history(args.history or args.lease.with_name("history.hex"))
        lineage = verify_lineage(raw, history, policies, path)
        # Independently restrict the demo to its pre-claim snapshot. This
        # comparison never establishes the relationship checked above.
        receipt = json.loads(RECEIPT.read_bytes())
        state = check_snapshot(receipt, policy, lease, sale)
        others, image, witness = material(policy, lease, sale, raw)
        verify_input(raw, sale.outputs[7], sale.outputs[7].script, witness, 1)
        digest = tx.hash256(tx.preimage_forkid(raw, 2, funds.outputs[0].value, funds.outputs[0].script, 65))
        print(json.dumps(dict(action="claim", scope="pinned_synthetic_preclaim_snapshot",
                              lineage=lineage, lineage_check="offline_raw_replay", compact_proof=False,
                              script_verifies_lineage=False, unsigned_tx=raw.serialize().hex(), candidate_id=sha256(raw.serialize()).hexdigest(),
                              owner=state.owner.hex(), terminal=lineage["terminal"], domain=lineage["domain"],
                              origin=state.round_id.hex(), credits=state.credits, zone=state.zone.hex(),
                              share_input=lineage["share"], lease_input=lineage["lease"],
                              payout_sats=100, fee_sats=5000, sighash=65, digest=tx.hash256(image).hex(),
                              funding_digest=digest.hex(), intent_hex=(b"\x09"+bytes(56)).hex(),
                              other_prevouts=others.hex(), owner_preimage=image.hex(), share_witness=witness.hex(),
                              share_script_verified=True, owner_signed=False, chain_verified=False,
                              currentness="unknown", expiry_verified=False)))
    except (ValueError, OSError, vm.ScriptError, BadSignatureError, MalformedPointError) as exc:
        parser.error(str(exc))
