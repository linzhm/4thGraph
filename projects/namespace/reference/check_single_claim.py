"""Build the isolated v10 two-name history, then exercise both claim inputs."""
from dataclasses import replace
from pathlib import Path
import argparse
import subprocess
import sys
from hashlib import sha256
import json
from tempfile import TemporaryDirectory
from build_direct_fixed_lease import build
from namespace_project.direct_fixed_lease_wasm import DirectLeaseWasm
from namespace_project._fixture import _key, sign_digest
from namespace_project.direct_fixed_delivery import prepare_open, prepare_settle
from namespace_project.direct_fixed_source import load_deploy, compile_profile
from namespace_project.path import PathState, script, tx
from namespace_project.single_claim import deployment, identity, material, prepare, edge, candidate
from offline_path_cli import PROJECT, funding
from offline_path_terminal import opening, sponsor, witnessed, FEES
from offline_five import verify_input, path_witness, vm
from offline_registration import advance
from offline_buyout import fixture_spend
from offline_transfer import prepare as transfer
from offline_claim import check_snapshot, RECEIPT
from claim_lineage import verify_lineage

CONFIG = PROJECT / "contract/direct-fixed/cases.named-five-v10.json"
BASE = PROJECT / "contract/direct-fixed/cases.raises-five-v9.json"


def check(directory):
    profile = load_deploy(CONFIG)
    policies, path = deployment(profile, compile_profile(load_deploy(BASE)))
    policy, child = policies["money"], policies["moneygod"]
    seller, buyer, bidder = _key(1), _key(2), _key(3)
    root = tx.Transaction((tx.Input(b"R"*32, 0),), (path.path(PathState()),))
    history = [root]
    live = {(root.txid_wire(), 0)}
    def apply(transaction, funds):
        live.add((funds.txid_wire(), 0))
        advance(live, transaction)
        history.append(transaction)
        return transaction

    def expand(previous, index, name):
        branch = edge(path, policies, name)
        funds = funding(previous, index)
        raw = branch.candidate(previous, index, funds, 0, name[-1])
        proof = path_witness(branch, previous, index, raw, name[-1])
        verify_input(raw, previous.outputs[index], path.code, proof)
        return apply(raw.with_script(0, proof), funds)

    parent, index = root, 0
    route = []
    for i in range(1,9):
        name = "moneygod"[:i]
        penultimate = parent
        parent = expand(parent, index, name)
        route.append(parent.txid())
        index = len(parent.outputs)-1
        if name == "money":
            opened = opening(policy, parent, prepare_open, seller[2], b"Z"*32, 6400, 114)
            apply(opened, sponsor(parent, 6400))
            funds = sponsor(opened, 0)
            issued = apply(witnessed(policy, opened, prepare_settle(
                policy, opened.serialize(), funds.serialize(), 0, **FEES)), funds)
            assert identity(issued.outputs[0])[:2] == (policy.domain, b"money.")
    sale = opening(child, parent, prepare_open, bidder[2], b"G"*32, 6400, 130)
    apply(sale, sponsor(parent, 6400))
    funds = sponsor(sale, 0)
    sold = apply(witnessed(child, sale, prepare_settle(
        child, sale.serialize(), funds.serialize(), 0, **FEES)), funds)
    assert identity(sold.outputs[0])[:2] == (policy.domain, b"moneygod.")
    funds = sponsor(issued, 2000)
    with TemporaryDirectory() as tmp:
        package = Path(tmp)/"lease"
        digest = build(PROJECT.parents[1], package, deploy=profile)["package"]["sha256"]
        wasm = DirectLeaseWasm(package/"manifest.json", digest)
        move = transfer(wasm.prepare_lease, policy, issued, funds, 0, seller[1], buyer[2], 5000)
        moved = move.assemble(lambda *a: sign_digest(seller[0], a[-1]), lambda *a: b"\x00").with_script(1,b"")
        verify_input(moved, issued.outputs[0], policy.lease_code, moved.inputs[0].script)
        apply(moved, funds)
    assert identity(moved.outputs[0]) == identity(issued.outputs[0])
    funds = sponsor(moved, 0)
    claim = prepare(policies, moved, sale, funds)
    def authorize(raw, prev, key, share=sale):
        others, image, proof = material(policy, prev, share, raw)
        payload = b"\x09"+bytes(56)+key[1]+sign_digest(key[0],tx.hash256(image))
        auth = script.push(others)+script.push(payload)+script.push(image)
        verify_input(raw, prev.outputs[0], policy.lease_code, auth)
        verify_input(raw, share.outputs[7], share.outputs[7].script, proof, 1)
        return raw.with_script(0, auth).with_script(1, proof)

    signed = authorize(claim, moved, buyer)
    assert signed.outputs[0] == moved.outputs[0]
    assert signed.outputs[1].value == 100 and signed.outputs[1].script[-22:-2] == buyer[2]
    domain, terminal, origin = identity(moved.outputs[0])
    receipt = dict(root=[root.txid(), 0], domain=domain.hex(), terminal=terminal.decode(), round=origin.hex(),
                   path=route, initial_lease=issued.txid(), child=identity(sold.outputs[0])[1].decode(),
                   child_delivery=sold.txid(), share=[sale.txid(), 7], current_lease=[moved.txid(), 0],
                   delivery_height=114, snapshot_height=132, quote=6400, payout=100, owner=buyer[2].hex(),
                   candidate=sha256(claim.serialize()).hexdigest(), claim=signed.txid(),
                   assumed_heights=True, chain_verified=False, unchanged_lease=True)
    check_snapshot(receipt, policy, moved, sale)
    rejected = []
    def reject(label, operation, error=vm.ScriptError):
        try:
            operation()
        except error:
            rejected.append(label)
            return
        raise ValueError("accepted "+label)

    # Recompute each changed preimage. A different input must fail even with
    # the real original parent supplied in the share witness.
    def share_check(raw, parent):
        proof = material(policy, parent, sale, raw)[2]
        verify_input(raw, sale.outputs[7], sale.outputs[7].script, proof, 1)

    reject("old_owner", lambda: authorize(claim, moved, seller))
    reject("redirected_share", lambda: share_check(candidate(moved,sale,funds,seller[2]), moved))
    reject("changed_lease", lambda: authorize(replace(claim, outputs=(issued.outputs[0], claim.outputs[1])), moved, buyer))
    reject("extra_lease", lambda: authorize(replace(claim, outputs=(*claim.outputs, moved.outputs[0])), moved, buyer))
    reject("wrong_name", lambda: share_check(candidate(sold, sale, funds, bidder[2]), sold))
    def mutate_code(offset):
        lock = bytearray(moved.outputs[0].script)
        lock[offset] ^= 1
        return replace(moved, outputs=(replace(moved.outputs[0], script=bytes(lock)), *moved.outputs[1:]))
    for label, offset in (("wrong_domain", 133), ("wrong_terminal", 165), ("wrong_round", 3)):
        changed = mutate_code(offset)
        altered = replace(move.transaction, outputs=changed.outputs)
        reject("transfer_"+label, lambda: fixture_spend(
            policy, issued, altered, seller, b"\x01"+moved.outputs[0].script[35:91]))
    for label, offset in (("wrong_domain",133), ("wrong_terminal",165)):
        changed = mutate_code(offset)
        reject(label, lambda: share_check(candidate(changed,sale,funds,buyer[2]),changed))
    wrong_index = replace(claim, inputs=(replace(claim.inputs[0], vout=1), *claim.inputs[1:]))
    reject("wrong_vout", lambda: share_check(wrong_index, moved))
    reject("unrelated_parent", lambda: share_check(claim, issued))
    # Swap the two namings at issuance, then replace the locked share with
    # an ordinary equal-value payment in a fresh OPEN preimage.
    bad_path = replace(path, free_output=edge(path, policies, "money").free_output)
    bad_free = replace(parent, outputs=(bad_path.free_output, *parent.outputs[1:]))
    bad_proof = path_witness(bad_path, penultimate, 2, bad_free, "d")
    reject("wrong_free", lambda: verify_input(bad_free, penultimate.outputs[2], path.code, bad_proof))
    from namespace_project.direct_fixed_delivery import _prepare
    plain = replace(sale, outputs=(*sale.outputs[:7], sale.outputs[2], *sale.outputs[8:])).with_script(0,b"")
    source = sponsor(parent,6400)
    payload = sale.outputs[0].script[35:139]
    proof = _prepare(child, plain, parent, source, source.outputs[0], (payload,), 5000)[1][0]
    reject("missing_share_lock", lambda: verify_input(plain, parent.outputs[0], child.auction_code, proof))
    receipt["script_rejected"] = rejected.copy()
    rejected.clear()
    # Exact-copy counterfeit passes local output checks. It is outside the
    # authenticated fixture history. No live or compact proof is implied.
    fake = replace(moved, locktime=1)
    fake_claim = candidate(fake, sale, funds, buyer[2])
    share_check(fake_claim, fake)
    reject("copied_lease", lambda: check_snapshot(receipt, policy, fake, sale), ValueError)
    reject("old_lease", lambda: check_snapshot(receipt, policy, issued, sale), ValueError)
    reject("expired", lambda: check_snapshot(dict(receipt, snapshot_height=114+105000), policy, moved, sale), ValueError)
    # A copied exact output, with an unrelated predecessor. Even verification
    # of both CLAIM inputs succeeds locally, since neither authenticates origin.
    copy = replace(moved, inputs=(replace(moved.inputs[0], txid=b"X"*32), moved.inputs[1]))
    assert copy.outputs == moved.outputs and copy.txid() != moved.txid()
    copy_claim = authorize(candidate(copy, sale, funds, buyer[2]), copy, buyer)
    def source(transaction, rows):
        return verify_lineage(transaction, rows, policies, path)
    relation = source(signed, history)
    assert relation["lease_output_sha256"] == sha256(moved.outputs[0].serialize()).hexdigest()
    assert relation["domain"] == domain.hex() and relation["terminal"] == terminal.decode()
    # Both legitimate heads derive without any receipt. Extending the
    # transcript consumes the first, changing the accepted claim input.
    early = candidate(issued, sale, funds, seller[2])
    assert source(early, history[:-1])["lease"] == [issued.txid(), 0]
    def fails(transaction, rows, expected):
        try:
            source(transaction, rows)
        except ValueError as exc:
            assert expected in str(exc), exc
        else:
            raise AssertionError("accepted "+expected)
    fails(early, history, "Lease input differs")
    fails(copy_claim, history, "Lease input differs")
    fails(copy_claim, [*history[:-1], copy], "disconnected source outpoint")
    fails(signed, [replace(root, locktime=1), *history[1:]], "wrong compiled v10 root")
    fails(signed, history[:3]+history[4:], "disconnected source outpoint")
    fails(replace(signed, outputs=(issued.outputs[0], signed.outputs[1])), history, "changed rooted state")
    fails(replace(signed, inputs=(signed.inputs[0], replace(signed.inputs[1], vout=6), signed.inputs[2])),
          history, "share input differs")
    fails(wrong_index, history, "Lease input differs")
    (directory/"history.hex").write_text("".join(t.serialize().hex()+"\n" for t in history))
    (directory/"claim.hex").write_text(signed.serialize().hex()+"\n")
    apply(signed,funds)
    fresh = sponsor(signed, 0)
    duplicate = authorize(candidate(signed, sale, fresh, buyer[2]), signed, buyer)
    reject("spent_share", lambda: apply(duplicate,fresh), ValueError)
    receipt["view_only_rejected"] = rejected
    receipt["copy_passes_share_script"] = True
    receipt["assumed_transfer_height"] = 131
    receipt["old_lease_owner"] = seller[2].hex()
    for label, transaction in (("lease", moved), ("sale", sale), ("funding", funds)):
        (directory/(label+".hex")).write_text(transaction.serialize().hex()+"\n")
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="new directory for the public fixture")
    options = parser.parse_args()
    with TemporaryDirectory() as temp:
        directory = options.export or Path(temp)/"case"
        directory.mkdir()
        receipt = check(directory)
        print(json.dumps(receipt, indent=2, sort_keys=True))
        identity_row = json.loads(subprocess.check_output(
            [sys.executable, PROJECT / "reference/offline_registration.py", "inspect-lease",
             "--lease", directory/"lease.hex"], timeout=30))
        assert identity_row["terminal"] == receipt["terminal"] and identity_row["domain"] == receipt["domain"]
        assert identity_row["origin"] == receipt["round"] and not identity_row["provenance_verified"]
        assert receipt == json.loads(RECEIPT.read_bytes())
        command = [sys.executable, PROJECT / "reference/offline_registration.py", "claim"]
        for label in ("lease","sale","funding"):
            command.extend(["--"+label,directory/(label+".hex")])
        result = json.loads(subprocess.check_output(command, timeout=30))
        assert result["candidate_id"] == receipt["candidate"] and result["share_script_verified"]
        assert not result["chain_verified"] and result["currentness"] == "unknown"
        assert result["lineage"]["lease"] == receipt["current_lease"]
        assert result["lineage"]["share"] == receipt["share"]
        assert result["lineage"]["round"] == receipt["round"]
        assert result["lineage"]["root"] == receipt["root"]
        assert result["lineage_check"] == "offline_raw_replay" and not result["script_verifies_lineage"]
        from offline_sale_cli import read_tx
        real = read_tx(directory/"lease.hex")
        stale = replace(real, inputs=(replace(real.inputs[0], txid=b"X"*32), real.inputs[1]))
        command.extend(["--history", directory/"history.hex"])
        forged = Path(temp)/"forged.hex"
        forged.write_text(stale.serialize().hex())
        incomplete = Path(temp)/"empty.hex"
        incomplete.write_bytes(b"")
        failure = subprocess.run([*command[:-1], incomplete], capture_output=True, timeout=30)
        assert failure.returncode and b"wrong compiled v10 root" in failure.stderr
        command[4] = forged
        failure = subprocess.run(command, capture_output=True, timeout=30)
        assert failure.returncode and b"CLAIM Lease input differs from derived head" in failure.stderr
        rows = (directory/"history.hex").read_text().splitlines()
        rows[-1] = stale.serialize().hex()
        swapped = Path(temp)/"swapped.hex"
        swapped.write_text("\n".join(rows)+"\n")
        command[-1] = swapped
        failure = subprocess.run(command, capture_output=True, timeout=30)
        assert failure.returncode and b"disconnected source outpoint" in failure.stderr
        print(json.dumps(result["lineage"], sort_keys=True), file=sys.stderr)
