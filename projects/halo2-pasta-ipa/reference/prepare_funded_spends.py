"""Prepare Halo2 spends offline from an exported shared regtest funding transaction."""

import argparse
import json
from pathlib import Path

from fourthgraph.benchmark.verifier_fixture import FEE_SAT_PER_KB, PREVOUT_VALUE
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.project_contract import ProjectContract

from abi_matrix import run_assembly
from contract_package import write_json
from halo2 import le
from shared_replay import build_inputs, check_engine, digest, run_engine


def funding_vout(parent, lock):
    matches = [index for index, output in enumerate(parent.outputs) if output.script == lock]
    if len(matches) != 1:
        raise ValueError("expected one funding output for each exact Halo2 lock")
    vout, = matches
    if parent.outputs[vout].value != PREVOUT_VALUE:
        raise ValueError(f"funding output {vout} differs from the shared prevout amount")
    return vout


def change_script(parent, vout):
    if not 0 <= vout < len(parent.outputs):
        raise ValueError("the selected change output is absent")
    script = parent.outputs[vout].script
    if len(script) != 25 or script[:3] != b"\x76\xa9\x14" or script[-2:] != b"\x88\xac":
        raise ValueError("the selected change output must be P2PKH")
    return script


def assemble(args, parent, output):
    locks, witnesses = build_inputs(output)
    vouts = {public: funding_vout(parent, lock) for public, lock in locks.items()}
    destination = change_script(parent, args.change_vout)
    for public, vout in vouts.items():
        manifest = args.packages / f"public-{public}" / "package" / "manifest.json"
        approval = args.approvals[public]
        host = ProjectContract(manifest, approval)
        if host.recognize(parent, vout) != {"status": "Match", "parameters": le(public).hex()}:
            raise ValueError(f"public {public}: funding output did not match the approved package")
        unsigned = Transaction((Input(parent.txid_wire(), vout),),
                               (Output(PREVOUT_VALUE - args.fee, destination),))
        for fixture, (witness_public, proof, original_unlock) in witnesses.items():
            name = f"{public}-with-{fixture}"
            stack, alternate = evaluate(original_unlock)
            if len(stack) != 1 or alternate or not stack[0].startswith(proof):
                raise ValueError(f"{fixture}: original unlock does not contain its proof")
            unlock, abi_receipt = run_assembly(output, name, approval, manifest, parent, unsigned, stack[0])
            if unlock != original_unlock:
                raise ValueError(f"{name}: ABI changed the original unlock")
            spend = unsigned.with_script(0, unlock)
            raw = spend.serialize()
            if args.fee * 1000 < len(raw) * FEE_SAT_PER_KB:
                raise ValueError(f"{name}: fee is below the shared fixture floor")
            context = {
                "schema": REQUEST_SCHEMA,
                "parents": [parent.serialize().hex()],
                "transaction_hex": raw.hex(),
                "utxo_heights": [args.utxo_height],
                "spend_height": args.spend_height,
                "activation_height": args.activation_height,
            }
            request = output / f"{name}-spend-request.json"
            write_json(request, context)
            receipt, _ = run_engine(request, spend, context, public == witness_public)
            (output / f"{name}.hex").write_text(raw.hex() + "\n", encoding="ascii")
            yield name, {
                "public": public,
                "witness_public": witness_public,
                "vout": vout,
                "fee_satoshis": args.fee,
                "lock_sha256": digest(locks[public]),
                "unlock_sha256": digest(unlock),
                "abi_receipt_sha256": abi_receipt,
                "spending_tx_bytes": len(raw),
                "offline_input_script": receipt,
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent-hex", type=Path, required=True)
    parser.add_argument("--packages", type=Path, required=True, help="ABI matrix output containing both packages")
    parser.add_argument("--approved-9-sha256", required=True)
    parser.add_argument("--approved-16-sha256", required=True)
    parser.add_argument("--change-vout", type=int, required=True)
    parser.add_argument("--fee", type=int, required=True)
    parser.add_argument("--utxo-height", type=int, required=True)
    parser.add_argument("--spend-height", type=int, required=True)
    parser.add_argument("--activation-height", type=int, required=True, help="Chronicle activation height")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.approvals = {9: args.approved_9_sha256, 16: args.approved_16_sha256}
    if not 0 < args.fee < PREVOUT_VALUE:
        parser.error("--fee must be positive and below the shared prevout amount")
    check_engine()
    parent = Transaction.parse(bytes.fromhex(args.parent_hex.read_text(encoding="ascii")))
    args.output.mkdir(parents=True, exist_ok=False)
    print(json.dumps({
        "scope": "candidate assembly and offline complete input Script at supplied heights",
        "node_utxo_membership": "not_checked",
        "funding_txid": parent.txid(),
        "parent_bytes": len(parent.serialize()),
        "cases": dict(assemble(args, parent, args.output)),
    }, indent=2))


if __name__ == "__main__":
    main()
