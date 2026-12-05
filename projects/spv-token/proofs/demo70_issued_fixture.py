"""One anchored 30-unit issuance right and its first authenticated payment."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from ecdsa.util import sigencode_der_canonize
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.spend_validation import validate_spend
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, amount, hash256, preimage_all

from lifecycle_profile import digest, fixture_key, require


ACCEPTANCE = Path(__file__).resolve().parents[1] / "acceptance"
PROFILE = "demo-70-issued-first-payment-candidate-v1"


def write(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def compile_lock(toolchain, out, name, source, entry, bindings):
    flags = [arg for key, value in bindings.items() for arg in ("--bind-bytes", f"{key}={value.hex()}")]
    process = subprocess.run(
        [sys.executable, "-m", "fourthgraph.cli", "build", str(ACCEPTANCE / source), "--kind", "script-builder",
         "--entry", entry, *flags], cwd=toolchain, text=True, capture_output=True)
    require(process.returncode == 0, f"{name}: {process.stdout}{process.stderr}")
    artifact = json.loads(process.stdout)
    code = bytes.fromhex(artifact["artifact"]["script_hex"])
    require(artifact["status"] == "passed" and sha256(code).hexdigest() == artifact["artifact"]["script_sha256"],
            f"{name}: inconsistent Script bytes")
    write(out / f"{name}.json", artifact)
    return code


def issuer_profile(manifest):
    policy, coins = manifest["policy"], manifest["coins"]
    anchor, right, minted = (coins[name] for name in ("genesis-anchor", "mint-right-a", "mint-a"))
    require(policy["issuance_rights"] == [30, 40] and policy["max_units"] == 70
            and anchor["holder"] == right["holder"] == policy["issuer"]
            and right["units"] == minted["units"] == 30 and minted["holder"] == "alice",
            "expected the frozen first Demo-70 issuance right")
    recipient, change = coins["split-a"]["units"], coins["split-a-change"]["units"]
    require(recipient > 0 and change > 0 and recipient + change == minted["units"],
            "expected the frozen first split quantities")
    return {
        "id": PROFILE, "approval": "test-only", "asset_id": policy["asset_id"],
        "base_policy_sha256": digest(policy), "issuer": policy["issuer"], "mint_holder": minted["holder"],
        "issued_right": "mint-right-a", "issued_units": right["units"], "other_right": "outside_this_slice",
        "bootstrap_sats": anchor["satoshis"], "right_sats": right["satoshis"],
        "previous_satoshis": minted["satoshis"], "recipient": "carol",
        "successor_units": [recipient, change], "continuation": "native_same_policy_without_groth16",
    }


def dual_issuer_profile(manifest):
    policy, coins = manifest["policy"], manifest["coins"]
    anchor = coins["genesis-anchor"]
    rights = []
    for name in ("a", "b"):
        right, minted, split, change, recipient = (coins[f"{i}"] for i in (
            f"mint-right-{name}", f"mint-{name}", f"split-{name}", f"split-{name}-change", f"transferred-{name}"))
        require(right["holder"] == policy["issuer"] and right["units"] == minted["units"]
                and split["holder"] == change["holder"] == minted["holder"]
                and split["units"] == recipient["units"] and split["units"] + change["units"] == minted["units"],
                f"invalid issuance or independent-transfer fixture for right {name}")
        rights.append({"id": name, "units": minted["units"], "right_sats": right["satoshis"],
                       "mint_sats": minted["satoshis"], "mint_holder": minted["holder"],
                       "split_units": split["units"], "change_units": change["units"], "recipient": recipient["holder"]})
    totals = [right["units"] for right in rights]
    require(anchor["holder"] == policy["issuer"] and totals == policy["issuance_rights"] == [30, 40]
            and sum(totals) == policy["max_units"] == 70, "invalid fixed dual issuance rights")
    return {"id": "demo-70-dual-issued-proof-v1", "approval": "test-only", "asset_id": policy["asset_id"],
            "base_policy_sha256": digest(policy), "issuer": policy["issuer"], "bootstrap_sats": anchor["satoshis"],
            "issuance_right_count": 2, "issued_units": sum(totals), "rights": rights,
            "state_encoding": "owner33-unsigned-units-v1", "disabled_actions": policy["disabled_actions"]}


def successors(toolchain, out, profile, identity):
    # The continuing lock reconstructs its own actual Script and preserves its policy constant.
    code = compile_lock(toolchain, out, "issued-successors-build", "token-successors.fth",
                        "continuing-token-code", {"policy-digest": identity})
    holders = (profile["recipient"], profile["mint_holder"])
    satoshis = (profile["previous_satoshis"] - 100 - 1200, 1200)
    require(satoshis[0] > 0, "the mint output must fund the first transfer")
    outputs = []
    for holder, units, value in zip(holders, profile["successor_units"], satoshis, strict=True):
        pubkey = fixture_key(holder).verifying_key.to_string("compressed")
        outputs.append(Output(value, push(pubkey + bytes([units])) + asm("OP_CODESEPARATOR") + code))
    return tuple(outputs)


def construct_issuance(toolchain, out, profile, identity, proof_lock, *, regtest=None):
    minted = Output(profile["previous_satoshis"], proof_lock)
    bootstrap, (mint,), cases = _construct_rights(toolchain, out, profile, identity, ((profile["right_sats"], minted),),
                                                 regtest=regtest)
    return bootstrap, mint, cases


def construct_dual_issuance(toolchain, out, profile, identity, proof_locks, *, regtest=None):
    specs = tuple((right["right_sats"], Output(right["mint_sats"], proof_lock))
                  for right, proof_lock in zip(profile["rights"], proof_locks, strict=True))
    return _construct_rights(toolchain, out, profile, identity, specs, regtest=regtest)


def _construct_rights(toolchain, out, profile, identity, specs, *, regtest):
    issuer = fixture_key(profile["issuer"])
    pubkey = issuer.verifying_key.to_string("compressed")
    stages = {}

    def lock(name, prev_sats, outputs):
        return compile_lock(toolchain, out, f"{name}-build", "token-lock-candidate.fth", "candidate-token-lock", {
            "transition-commitment": hash256(identity + hash256(b"".join(output.serialize() for output in outputs))),
            "previous-amount": amount(prev_sats), "owner-key": pubkey,
        })

    suffixes = ("-a", "-b") if len(specs) == 2 else ("",)
    rights = tuple(Output(sats, lock("mint-right" + suffix, sats, (minted,)))
                   for suffix, (sats, minted) in zip(suffixes, specs, strict=True))
    bootstrap_lock = lock("issuance-anchor", profile["bootstrap_sats"], rights)
    anchor = Output(profile["bootstrap_sats"], bootstrap_lock)
    bootstrap = (regtest.anchor(anchor) if regtest else
                 Transaction((Input(sha256(identity + b"issuance-anchor").digest(), 0),), (anchor,)))

    def spend(name, parent, vout, outputs, height, signer=issuer, expected="accepted"):
        previous = parent.outputs[vout]
        tx = Transaction((Input(parent.txid_wire(), vout),), outputs)
        preimage = preimage_all(tx, 0, previous.value, previous.script)
        signature = signer.sign_digest_deterministic(hash256(preimage), hashfunc=sha256,
                                                     sigencode=sigencode_der_canonize)
        tx = tx.with_script(0, push(signature + b"\x41") + push(identity) + push(preimage))
        heights = [height - 1]
        if regtest:
            height, heights = regtest.context((parent,))
        request = {"schema": "4thgraph.spend-request/1", "transaction_hex": tx.serialize().hex(),
                   "parents": [parent.serialize().hex()], "spend_height": height, "activation_height": 2,
                   "utxo_heights": heights}
        result = validate_spend(request)
        require(result["txid"] == tx.txid() and result["status"] == expected, f"{name}: {result}")
        if regtest and expected == "accepted":
            regtest.include(name, tx, (parent,), height=height)
        elif regtest and len(specs) == 2:
            regtest.reject(name, tx)
        write(out / f"{name}.input.json", request)
        write(out / f"{name}.script.json", result)
        stages[name] = {"spend_request": f"{name}.input.json", "script": expected, "txid": tx.txid(),
                        "prevout": Outpoint(parent.txid_wire(), vout).text(),
                        "wire_sha256": sha256(tx.serialize()).hexdigest(),
                        "selected_output": Outpoint(tx.txid_wire(), 0).text(),
                        "output_script_sha256": sha256(outputs[0].script).hexdigest(),
                        "successor_outpoints": [Outpoint(tx.txid_wire(), i).text() for i in range(len(outputs))]}
        return tx

    if len(rights) == 2:
        spend("genesis-swapped-rights", bootstrap, 0, rights[::-1], 4, expected="rejected")
    genesis = spend("genesis-right", bootstrap, 0, rights, 4)
    mints = []
    for vout, (suffix, (_, minted)) in enumerate(zip(suffixes, specs, strict=True)):
        height = 5 + vout
        if len(rights) == 2:
            spend("mint-wrong-right" + suffix, genesis, vout, (specs[1 - vout][1],), height, expected="rejected")
        holder = profile["rights"][vout]["mint_holder"] if len(rights) == 2 else profile["mint_holder"]
        spend("mint-wrong-signer" + suffix, genesis, vout, (minted,), height, signer=fixture_key(holder), expected="rejected")
        spend("mint-wrong-output" + suffix, genesis, vout, (Output(minted.value - 1, minted.script),), height,
              expected="rejected")
        mints.append(spend("authorized-mint" + suffix, genesis, vout, (minted,), height))
    return bootstrap, tuple(mints), stages


def verify_delivery(approved_anchor, payment_outputs, requests):
    """Replay exact parents starting from the independently selected issuance anchor."""
    selected = approved_anchor
    prior_wire = None
    rows = []
    for request in requests:
        parent_wire, = request["parents"]
        parent = Transaction.parse(bytes.fromhex(parent_wire))
        tx = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
        (txin,) = tx.inputs
        require(Outpoint(txin.txid, txin.vout).text() == selected and txin.txid == parent.txid_wire()
                and (prior_wire is None or parent_wire == prior_wire), "lineage: unexpected parent or outpoint")
        result = validate_spend(request)
        require(result["status"] == "accepted" and result["txid"] == tx.txid(), "lineage: Script rejected")
        prior_wire = tx.serialize().hex()
        selected = Outpoint(tx.txid_wire(), 0).text()
        rows.append({"txid": tx.txid(), "selected_outpoint": selected, "script": result["status"]})
    require(len(rows) == 3 and tx.outputs == payment_outputs, "lineage: unexpected payment outputs or stage count")
    return {"approved_anchor": approved_anchor, "stages": rows, "received_outpoint": selected}


def receive_issued(out, approved_anchor, payment_outputs):
    paths = ("genesis-right.input.json", "authorized-mint.input.json", "first-issued-payment.input.json")
    requests = [json.loads((out / path).read_bytes()) for path in paths]
    accepted = verify_delivery(approved_anchor, payment_outputs, requests)
    mismatched = deepcopy(requests)
    mismatched[-1]["parents"] = [requests[0]["transaction_hex"]]
    try:
        verify_delivery(approved_anchor, payment_outputs, mismatched)
    except ValueError as error:
        require(str(error) == "lineage: unexpected parent or outpoint", "unexpected evidence control result")
        accepted["mismatched_mint_parent"] = "rejected"
    else:
        raise ValueError("receipt accepted a mismatched mint parent")
    return accepted
