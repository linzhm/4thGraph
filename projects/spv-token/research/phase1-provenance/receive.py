"""Verify a requested SPV Token outpoint against recipient-approved parameters."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def receive(packet, route, target, anchor, asset, *, expected_tip=None):
    import companion
    import reference
    from regtest import check_inclusions

    if route not in ("reference", "companion"):
        raise ValueError("unknown verification route")
    if "stages" in packet:
        exact = route == "reference" and packet["route"] == "reference_exact"
        if packet["network"] != "regtest" or (packet["route"] != route and not exact):
            raise ValueError("unexpected capture profile")
        if expected_tip is None:
            raise ValueError("supply the independently selected regtest tip for this capture")
        if exact:
            from regtest_exact import STAGES
            check_inclusions(packet, expected_tip, stage_names=STAGES)
        else:
            check_inclusions(packet, expected_tip)
        raw = [bytes.fromhex(stage["raw"]) for stage in packet["stages"].values()]
    else:
        if expected_tip is not None:
            raise ValueError("raw packet has no inclusion evidence")
        raw = [bytes.fromhex(x) for x in packet["transactions"].values()]
    verify = companion.verify if route == "companion" else reference.verify
    state = verify(raw, target, anchor, asset)
    from fourthgraph.bsv.transaction import Transaction, hash256
    selected_id = bytes.fromhex(target[0])[::-1]
    selected = next(Transaction.parse(tx) for tx in raw if hash256(tx) == selected_id)
    return dict(satoshis=selected.outputs[target[1]].value, outpoint=list(target), anchor=anchor, historical_authorization="verified",
                state=state.public(), regtest_inclusion_tip=expected_tip,
                current_unspent="unknown", unique_raw_bytes=sum(map(len, raw)))


def receive_proof(args):
    """Verify detached proof bytes from an independent claim and a locally pinned VK."""
    needed = ("stage", "owner", "amount", "revision", "satoshis", "vk", "vk_sha256")
    missing = [name for name in needed if getattr(args, name) is None]
    if missing:
        raise ValueError(f"{args.route} receipt requires " + ", ".join("--" + x.replace("_", "-") for x in missing))
    inclusion_fields = (args.tip, args.headers, args.inclusion)
    if any(inclusion_fields) and not all(inclusion_fields):
        raise ValueError("a separate inclusion receipt requires --tip, --headers and --inclusion")
    claim = {name: getattr(args, name) for name in ("stage", "anchor", "asset", "txid", "vout",
                                                     "owner", "amount", "revision", "satoshis")}
    expected = json.dumps(claim, sort_keys=True, separators=(",", ":")).encode()
    opening = args.opening.read_bytes() if args.opening is not None else expected
    if opening != expected:
        raise ValueError("presented output opening differs from the independent payment request")
    with TemporaryDirectory() as temp:
        request = Path(temp) / "claim.json"
        request.write_bytes(opening)
        mode = {"flat": "verify", "recursive": "bn-verify", "recursive-repeat": "bn-repeat-verify",
                "recursive-bw6": "authrec-verify"}[args.route]
        if args.verifier_bin:
            command = [str(args.verifier_bin.resolve())]
            directory = temp
        else:
            command = ["go", "run", "-mod=readonly", "-buildvcs=false", "."]
            directory = Path(__file__).resolve().parent / "flat"
        result = subprocess.run(
            [*command, "-mode", mode, "-stage", args.stage, "-claim", str(request),
             "-vk", str(args.vk.resolve()), "-vk-sha256", args.vk_sha256,
             "-proof", str(args.packet.resolve())], cwd=directory, text=True, capture_output=True)
        if result.returncode:
            raise ValueError(result.stderr.strip() or result.stdout.strip() or "proof verification failed")
        decision = json.loads(result.stdout)
        if decision.get("accepted") is not True:
            raise ValueError("native verifier returned no acceptance")
    receipt = dict(outpoint=[args.txid, args.vout], claim=claim, historical_authorization="verified",
                   proof_bytes=args.packet.stat().st_size, ancestor_bytes_read_by_receiver=0,
                   native_verify_s=decision.get("verify_s"),
                   regtest_inclusion_tip=None, current_unspent="unknown")
    if args.inclusion:
        from inclusion import included
        receipt["inclusion"] = included(args.txid, args.tip, args.headers.read_bytes(),
                                        args.inclusion.read_bytes())
        receipt["regtest_inclusion_tip"] = args.tip
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("--route", choices=("recursive", "recursive-repeat", "recursive-bw6", "flat",
                                            "reference", "companion"), required=True)
    parser.add_argument("--anchor", required=True, help="recipient-approved anchor txid in display order")
    parser.add_argument("--asset", required=True, help="approved asset ID in canonical byte order (hex)")
    parser.add_argument("--txid", required=True, help="requested transaction ID in display order")
    parser.add_argument("--vout", required=True, type=int)
    parser.add_argument("--tip", help="independently selected tip hash for regtest captures")
    parser.add_argument("--headers", type=Path, help="independent regtest headers for a proof receipt")
    parser.add_argument("--inclusion", type=Path, help="separate Merkle path for this payment txid")
    parser.add_argument("--opening", type=Path, help="sender's canonical compact JSON output opening")
    parser.add_argument("--owner", help="expected compressed owner key (hex)")
    parser.add_argument("--amount", type=int, help="expected token units")
    parser.add_argument("--revision", type=int, help="expected state revision")
    parser.add_argument("--satoshis", type=int, help="expected satoshi value of the selected output")
    parser.add_argument("--stage", choices=("merge", "next", "roll"), help="approved proof circuit shape")
    parser.add_argument("--vk", type=Path, help="verification key file")
    parser.add_argument("--vk-sha256", help="independently approved digest of that verification key")
    parser.add_argument("--verifier-bin", type=Path, help="prebuilt trusted flat-module executable")
    args = parser.parse_args()
    try:
        if args.route in ("recursive", "recursive-repeat", "recursive-bw6", "flat"):
            print(json.dumps(receive_proof(args), indent=2))
            return
        if any(value is not None for value in (args.stage, args.vk, args.vk_sha256,
                                                args.verifier_bin, args.headers, args.inclusion, args.opening)):
            raise ValueError("proof-verifier options require a detached proof route")
        packet = json.loads(args.packet.read_text())
        receipt = receive(packet, args.route, (args.txid, args.vout), args.anchor,
                          bytes.fromhex(args.asset), expected_tip=args.tip)
        if args.satoshis is not None and receipt["satoshis"] != args.satoshis:
            raise ValueError("target satoshis differ from payment request")
        for name in ("amount", "owner", "revision"):
            expected = getattr(args, name)
            if expected is not None and receipt["state"][name] != expected:
                raise ValueError(f"target {name} differs from payment request")
    except (KeyError, IndexError, TypeError, ValueError, RuntimeError, OSError) as error:
        parser.exit(1, f"Receipt rejected: {error}\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
