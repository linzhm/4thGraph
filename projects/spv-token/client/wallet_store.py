"""Persist and replay exact managed Token receipts in a local wallet."""

from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from lifecycle import integer, wire
from managed_lifecycle import ManagedPrepared
from proof_lineage import ACTIVE_STATE, MANAGED_STATE, parse_outpoint, verify_lineage
from shared.transaction import Transaction, hash256
from spv_payment import RegtestHeaderChain
from wallet_receipt import BlockInclusion


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def normalize_outpoint(value):
    txid, vout = parse_outpoint(value)
    return f"{txid[::-1].hex()}:{vout}"


def checked_receipt(policy, expectation, requests, *, wallet_checkpoints=None):
    if (policy.get("network") not in ("regtest", "testnet") or policy.get("state_encoding") not in (MANAGED_STATE, ACTIVE_STATE)
            or expectation.get("kind") != "token"):
        raise ValueError("wallet storage requires a supported Demo-70 token expectation and explicit network")
    verified = verify_lineage(policy, expectation, requests, wallet_checkpoints=wallet_checkpoints)
    profile = policy.get("profile")
    if profile is not None:
        if sha256(canonical(profile).encode()).hexdigest() != verified["profile_sha256"]:
            raise ValueError("asset manifest does not match the pinned token profile")
        verified["asset_id"] = wire(profile["asset_id"], 32).hex()
    return {**verified, "network": policy["network"]}


def import_coin(path, policy, expectation, requests):
    verified = checked_receipt(policy, expectation, requests)
    outpoint = verified["outpoint"]
    # Store the selected policy and original receipt once, after verification.
    record = {"policy": policy, "expectation": {**expectation, "outpoint": outpoint}, "requests": requests}
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS token_receipts(outpoint TEXT PRIMARY KEY, receipt TEXT NOT NULL) WITHOUT ROWID")
        added = db.execute("INSERT INTO token_receipts VALUES (?, ?) ON CONFLICT(outpoint) DO NOTHING",
                           (outpoint, canonical(record))).rowcount == 1
        if not added:
            saved, = db.execute("SELECT receipt FROM token_receipts WHERE outpoint = ?", (outpoint,)).fetchone()
            if json.loads(saved)["policy"] != policy:
                raise ValueError("the wallet already has this outpoint under a different local policy")
    return {**verified, "wallet_import": "added" if added else "already_known"}


def load_coin(path, outpoint):
    outpoint = normalize_outpoint(outpoint)
    if not path.is_file():
        raise ValueError("wallet database does not exist")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = None
        if has_table(db, "token_receipts"):
            row = db.execute("SELECT receipt FROM token_receipts WHERE outpoint = ?", (outpoint,)).fetchone()
        if row is None and has_table(db, "verified_checkpoints"):
            saved = load_checkpoint(db, outpoint)
            if saved is not None:
                return saved, saved["verified"]
    if row is None:
        raise ValueError("exact token outpoint is not in this wallet")
    record = json.loads(row[0])
    verified = checked_receipt(record["policy"], record["expectation"], record["requests"])
    if verified["outpoint"] != outpoint:
        raise ValueError("stored receipt does not match the wallet outpoint")
    return record, verified


def has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def load_checkpoint(db, outpoint):
    row = db.execute("SELECT receipt FROM verified_checkpoints WHERE outpoint = ?", (outpoint,)).fetchone()
    return None if row is None else json.loads(row[0])


def save_checkpoint(path, policy, raw, verified, evidence):
    # This table is local wallet state. Checkpoints are created by a replay, never imported from another wallet.
    txid, vout = parse_outpoint(verified["outpoint"])
    tx = Transaction.parse(wire(raw))
    if tx.txid_wire() != txid or vout >= len(tx.outputs):
        raise ValueError("checkpoint output differs from the verified outpoint")
    verified = {**verified, "stages": [verified["stages"][-1]],
                "output_sha256": sha256(tx.outputs[vout].serialize()).hexdigest(), "checkpoint_evidence": evidence}
    record = {"policy": policy, "requests": [{"transaction_hex": raw}], "verified": verified}
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS verified_checkpoints(outpoint TEXT PRIMARY KEY, receipt TEXT NOT NULL) WITHOUT ROWID")
        added = db.execute("INSERT INTO verified_checkpoints VALUES (?, ?) ON CONFLICT(outpoint) DO NOTHING",
                           (verified["outpoint"], canonical(record))).rowcount == 1
        if not added:
            saved = load_checkpoint(db, verified["outpoint"])
            if (saved["policy"] != policy or saved["verified"]["stages"] != verified["stages"]
                    or saved["verified"]["output_sha256"] != verified["output_sha256"]):
                raise ValueError("the wallet already has a different checkpoint for this outpoint")
    return {**verified, "wallet_checkpoint": "added" if added else "already_known"}


def checkpoint_coin(path, outpoint):
    record, verified = load_coin(path, outpoint)
    evidence = verified.get("checkpoint_evidence", "issuance-lineage-replay")
    return save_checkpoint(path, record["policy"], record["requests"][-1]["transaction_hex"], verified, evidence)


def renew_coin(path, policy, expectation, request):
    tx = Transaction.parse(wire(request["transaction_hex"]))
    if not path.is_file():
        raise ValueError("wallet database does not exist")
    checkpoints = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not has_table(db, "verified_checkpoints"):
            raise ValueError("wallet contains no locally verified checkpoints")
        for txin in tx.inputs[:-1]:
            outpoint = f"{txin.txid[::-1].hex()}:{txin.vout}"
            checkpoint = load_checkpoint(db, outpoint)
            if checkpoint is None:
                raise ValueError(f"missing wallet checkpoint for token input {outpoint}")
            if checkpoint["policy"] != policy or checkpoint["verified"]["outpoint"] != outpoint:
                raise ValueError(f"wallet checkpoint differs from the selected policy or outpoint {outpoint}")
            checkpoints[outpoint] = checkpoint["verified"]
    verified = checked_receipt(policy, expectation, [request], wallet_checkpoints=checkpoints)
    return save_checkpoint(path, policy, request["transaction_hex"], verified, "direct-parent-script-replay")


def observed_at_tip(view, tip_hash, outpoint):
    """Apply the 4thGraph chain-evidence observation scope to the chosen view."""
    observation = view.get("observation")
    if observation is None:
        return "missing", "unknown"
    if not isinstance(observation, dict):
        return "invalid_observation", "unknown"
    source = view.get("observation_source")
    if not isinstance(source, str) or not source or observation.get("source") != source:
        return "source_not_accepted", "unknown"
    if observation.get("network") != view["network"]:
        return "wrong_network", "unknown"
    try:
        observed_outpoint = normalize_outpoint(observation.get("outpoint"))
        observed_tip = wire(observation.get("tip_hash"), 32).hex()
    except ValueError:
        return "invalid_observation", "unknown"
    if observed_outpoint != outpoint:
        return "wrong_outpoint", "unknown"
    if observed_tip != tip_hash:
        return "different_tip", "unknown"
    evidence = observation.get("evidence_id")
    if not isinstance(evidence, str) or not evidence or observation.get("status") not in ("spent", "unspent"):
        return "invalid_observation", "unknown"
    return "at_adopted_tip", observation["status"]


def chain_status(verified, view):
    if view is None:
        return {"inclusion": "unchecked", "confirmations": None, "confirmation": "unknown", "current_spend": "unknown",
                "observation_scope": "missing", "spendable_at_selected_tip": False}
    if verified["network"] != "regtest" or view["network"] != "regtest":
        raise ValueError("offline wallet chain views require the regtest profile")
    headers = RegtestHeaderChain(tuple(wire(header, 80) for header in view["headers"]))
    block_ids = [hash256(header)[::-1].hex() for header in headers.headers]
    tip_hash = wire(view["tip_hash"], 32).hex()
    if block_ids[-1] != tip_hash:
        raise ValueError("header snapshot does not match the selected tip")
    confirmations, confirmation, inclusion, included_height = None, "unknown", "unchecked", None
    proof = view.get("proof")
    if proof is not None:
        block = wire(proof["block_hash"], 32).hex()
        inclusion = "block_not_on_view"
        if block in block_ids:
            height = block_ids.index(block)
            txid, _ = parse_outpoint(verified["outpoint"])
            branch = BlockInclusion(headers.headers[height], height, proof["index"], proof["leaf_count"],
                                    tuple(wire(item, 32) for item in proof["siblings"]))
            try:
                branch.verify(txid)
            except ValueError:
                inclusion = "invalid_merkle_proof"
            else:
                included_height = height
                confirmations = headers.confirmations(branch)
                threshold = integer(view.get("min_confirmations", 1), minimum=1)
                confirmation = "threshold_met" if confirmations >= threshold else "insufficient"
                inclusion = "verified"

    is_burn = verified.get("kind") == "burn"
    scope, status = ("not_applicable", "unknown") if is_burn else observed_at_tip(view, tip_hash, verified["outpoint"])
    replay_height_matches = included_height is not None and included_height == verified["stages"][-1]["replay_height"]
    spendable = (confirmation == "threshold_met" and status == "unspent" and not verified.get("frozen")
                 and replay_height_matches)
    observation = view.get("observation") if not is_burn and isinstance(view.get("observation"), dict) else {}
    return {"inclusion": inclusion, "confirmations": confirmations, "confirmation": confirmation,
            "included_height": included_height, "replay_height_matches_inclusion": replay_height_matches,
            "current_spend": status, "observation_scope": scope, "observation_source": observation.get("source"),
            "observation_evidence_id": observation.get("evidence_id"), "spendable_at_selected_tip": spendable,
            "observed_tip": {"height": len(block_ids) - 1, "block_hash": tip_hash}}


def wallet_chain_status(record, verified, view, *, node=None, receipt=None, spending=None):
    if node is None:
        if receipt is not None or spending is not None:
            raise ValueError("live wallet evidence requires the selected testnet node")
        return chain_status(verified, view)
    if view is not None or receipt is None:
        raise ValueError("live wallet verification requires its inclusion receipt and a single chain source")
    from managed_testnet import live_chain_status, require_policy

    require_policy(record["policy"])
    raw = wire(record["requests"][-1]["transaction_hex"])
    return live_chain_status(node, verified, raw, receipt, spending)


def show_coin(path, outpoint, view=None, *, node=None, receipt=None, spending=None):
    record, verified = load_coin(path, outpoint)
    return {**verified, **wallet_chain_status(record, verified, view, node=node, receipt=receipt, spending=spending)}


def prepare_payment(path, outpoint, request, *, view=None, offline_preview=False, node=None, receipt=None, spending=None):
    if offline_preview and (view is not None or node is not None):
        raise ValueError("an offline wallet preview uses no chain view")
    record, verified = load_coin(path, outpoint)
    result = {**verified, **wallet_chain_status(record, verified, view, node=node, receipt=receipt, spending=spending)}
    if verified.get("frozen"):
        raise ValueError("a frozen wallet output cannot be transferred")
    if not offline_preview and not result["spendable_at_selected_tip"]:
        raise ValueError("wallet transfer requires confirmed, unspent evidence at the selected tip")
    if "token" in request:
        raise ValueError("the token input is selected from the stored wallet receipt")
    _, vout = parse_outpoint(verified["outpoint"])
    token = {"transaction": record["requests"][-1]["transaction_hex"], "vout": vout}
    intent = {**request, "token": token}
    prepared = ManagedPrepared.build(record["policy"], "transfer", intent)
    if node is not None:
        verifier = prepared.parents[1]
        if node.observe(verifier, 0) != "unspent":
            raise ValueError("wallet transfer requires an unspent verifier funding output at the selected tip")
        node.ensure_tip()
        result["verifier_funding"] = {"outpoint": f"{verifier.txid()}:0", "current_spend": "unspent",
                                      "observation_source": "validating-node-gettxout"}
    return {"wallet": result, "intent": intent, "signing": prepared.signer_request(), "proving": prepared.proving_request(),
            "preparation": "offline-preview" if offline_preview else "observed-token-at-tip"}
