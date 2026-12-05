"""Measure repeated fresh Demo-70 proof payments and local checkpoint renewal."""

from hashlib import sha256
import json
import sqlite3
import sys
from time import perf_counter

from ecdsa.util import sigencode_der_canonize
from fourthgraph.bsv.script import script_operations
from fourthgraph.verification.bls12381.verifier import public_signals

from build_demo70_same_spend import LINKER, checksum, command, limb_values, link_lock, read, require, write
from lifecycle_profile import fixture_key
from regtest_mint import sign_p2pkh
from shared.pushtx import PUBLIC
from shared.script import asm, push
from shared.transaction import Input, Output, Transaction


HOLDERS = ("alice", "carol", "dave", "alice", "carol", "dave")
UNITS = 12


def save(path, value):
    write(path, value)
    return path


def measure(cli, evidence, out, node, make_snapshot, policy, report, toolchain, snarkjs):
    from managed_testnet import submit_managed
    from testnet_rpc import export_probe
    from wallet_store import checkpoint_coin, import_coin, prepare_payment, renew_coin, show_coin

    require(command("git", "rev-parse", "HEAD", cwd=toolchain).strip() == LINKER
            and not command("git", "status", "--porcelain", cwd=toolchain).strip(), "use the clean pinned #240 linker")
    require(report["profile"]["approval"] == "test-only", "renewal measurement requires a test-only policy")
    manifest = read(evidence / "prover-manifest.json")
    require(manifest["profile_sha256"] == policy["profile_sha256"], "proof manifest belongs to a different policy")
    params = manifest["builds"]["demo70_continuing_proof"]

    def artifact(name):
        record = params["files"][name]
        path = evidence / record["path"]
        require(checksum(path) == record["sha256"], f"pinned {name} differs from the original build")
        return path

    zkey, vk, calculator, wasm = (artifact(name) for name in ("proving_key", "verification_key", "witness_entry", "witness_wasm"))
    sponsor = fixture_key(report["profile"]["proof_funding_role"])
    sponsor_pub = sponsor.verifying_key.to_string("compressed")
    suffix = push(sponsor_pub) + asm("OP_CHECKSIGVERIFY") + push(PUBLIC) + asm("OP_CHECKSIG")
    identity = bytes.fromhex(policy["profile_sha256"])
    verifier, linked = link_lock(toolchain, out, vk, suffix, {
        "policy-packet": b"".join(value.to_bytes(16, "little") for value in limb_values(identity)),
        "holder-key": sponsor_pub, "binding-key": PUBLIC,
    }, source="token-proof-companion.fth", entry="continuing-proof-companion")
    require(sha256(verifier).hexdigest() == policy["verifier_lock_sha256"], "linked verifier differs from the issued policy")

    def lineage(names):
        return [read(evidence / report["cases"][name]["spend_request"]) for name in names]

    def expected(tx, vout, holder):
        return {"outpoint": f"{tx.txid()}:{vout}", "kind": "token", "units": UNITS, "frozen": False,
                "owner": fixture_key(holder).verifying_key.to_string("compressed").hex()}

    opening = lineage(("genesis-right", "authorized-mint", "first-payment"))
    raw = bytes.fromhex(opening[-1]["transaction_hex"])
    parent, vout = Transaction.parse(raw), 1
    seed = expected(parent, vout, HOLDERS[0])
    wallets = [out / f"recipient-{number}.sqlite" for number in (1, 2)]
    for wallet in wallets:
        import_coin(wallet, policy, seed, opening)
        checkpoint_coin(wallet, seed["outpoint"])
        # The fixture deliberately removes its own warm-up history before measuring renewal.
        with sqlite3.connect(wallet) as db:
            db.execute("DROP TABLE token_receipts")
            db.execute("VACUUM")

    n = len(HOLDERS) - 1
    budget = report["deployment_fee_budget"]
    proof_sats = budget["companion_satoshis"]
    allocation = proof_sats + budget["companion_funding_fee_satoshis"]
    capital = node.capital
    slot = len(capital.outputs) - 2
    reserve = capital.outputs[slot]
    remaining = reserve.value - n * allocation - 1000
    require(remaining > 0 and node.funding_key is not None, "expected the signed regtest capital reserve")
    split = Transaction((Input(capital.txid_wire(), slot),), (Output(allocation, reserve.script),) * n
                        + (Output(remaining, reserve.script),))
    split = node.include("renewal-capital", sign_p2pkh(split, capital, slot, node.funding_key), (capital,))
    policy_path = save(out / "policy.json", policy)
    rows = []
    for i, (owner, recipient) in enumerate(zip(HOLDERS[:-1], HOLDERS[1:], strict=True)):
        name = f"renewal-hop-{i + 1}"
        run_dir = out / name
        run_dir.mkdir()
        funding = Transaction((Input(split.txid_wire(), i),), (Output(proof_sats, verifier),))
        funding = node.include(f"{name}-funding", sign_p2pkh(funding, split, i, node.funding_key), (split,))
        snapshot = make_snapshot()
        source = expected(parent, vout, owner)
        receipt = export_probe(snapshot, parent.txid())
        payment = {"recipient": {"units": UNITS, "owner": fixture_key(recipient).verifying_key.to_string("compressed").hex()},
                   "verifier": funding.serialize().hex()}
        plan = prepare_payment(wallets[i % len(wallets)], source["outpoint"], payment, node=snapshot, receipt=receipt)
        witness = save(run_dir / "witness-input.json", plan["proving"]["witness"])
        wtns, proof, signals = (run_dir / filename for filename in ("proof.wtns", "proof.json", "public.json"))
        start = perf_counter()
        command("node", calculator, wasm, witness, wtns, cwd=run_dir)
        command(snarkjs, "groth16", "prove", zkey, wtns, proof, signals, cwd=run_dir)
        prove_seconds = perf_counter() - start
        require(read(signals) == plan["proving"]["public_signals"]
                and "OK!" in command(snarkjs, "groth16", "verify", vk, signals, proof, cwd=run_dir),
                f"{name}: fresh proof differs from the selected payment")
        packet, _ = script_operations(linked.verifier.witness(
            public_signals(signals.read_bytes()), proof.read_text(), sources=linked.inputs))
        require(packet[0] == 0x4d and int.from_bytes(packet[1:3], "little") == len(packet) - 3, "invalid proof packet")
        material = save(run_dir / "operator-proof.json", {"packet": packet[3:].hex(), "public_signals": read(signals)})
        signatures = {}
        for role, key in zip(plan["signing"]["roles"], (fixture_key(owner), sponsor), strict=True):
            signatures[role["role"]] = key.sign_digest_deterministic(bytes.fromhex(role["digest"]), hashfunc=sha256,
                                                                    sigencode=sigencode_der_canonize).hex()
        parents = parent, funding
        height, heights = node.context(parents)
        assembled = command(sys.executable, cli, "assemble", "transfer", "--policy", policy_path,
                            "--intent", save(run_dir / "intent.json", plan["intent"]),
                            "--signatures", save(run_dir / "signatures.json", signatures), "--proof", material,
                            "--context", save(run_dir / "context.json", {"spend_height": height, "input_heights": heights}),
                            cwd=run_dir)
        signed = json.loads(assembled)
        checked = submit_managed(snapshot, policy, signed, check_only=True)
        require(checked["node_script"] == "verified" and checked["meets_observed_fee_floor"] is True,
                f"{name}: the new spend failed isolated node preflight")
        transaction = Transaction.parse(bytes.fromhex(signed["signed_transaction"]))
        node.include(name, transaction, parents, height=height)
        require(len(transaction.inputs) == 2 and len(transaction.outputs) == 1, "expected same-shape no-change transfers")
        request = {"schema": "4thgraph.spend-request/1", "transaction_hex": transaction.serialize().hex(),
                   "parents": [item.serialize().hex() for item in parents], "spend_height": height,
                   "utxo_heights": heights, "activation_height": policy["chronicle_activation_height"]}
        save(run_dir / "spend-request.json", request)

        target = expected(transaction, 0, recipient)
        snapshot = make_snapshot()
        probe = export_probe(snapshot, transaction.txid())
        save(run_dir / "receipt.json", probe)
        for wallet in wallets:
            renewed = renew_coin(wallet, policy, target, request)
            shown = show_coin(wallet, target["outpoint"], node=snapshot, receipt=probe)
            require(renewed["ancestor_transactions_replayed"] == 0 and len(renewed["stages"]) == 1
                    and shown["spendable_at_selected_tip"], f"{name}: wallet did not renew using only direct parents")
        rows.append({"height": height, "txid": transaction.txid(), "settlement_bytes": len(transaction.serialize()),
                     "verifier_funding_bytes": len(funding.serialize()), "parent_bytes": sum(len(item.serialize()) for item in parents),
                     "witness_bytes": wtns.stat().st_size, "proof_packet_bytes": len(packet) - 3,
                     "receipt_bytes": (run_dir / "receipt.json").stat().st_size, "witness_and_proving_seconds": prove_seconds,
                     "ancestor_transactions_replayed_per_wallet": 0})
        parent, vout = transaction, 0

    return {"scope": "fresh-isolated-regtest-wallet-local-renewal", "hops": rows, "wallets": len(wallets),
            "issued_policy_sha256": policy["profile_sha256"], "domain_size": params["measured_domain_size"],
            "portable_recursive_renewal": "pending"}
