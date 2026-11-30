"""Ordinary local-step receipts for the bounded mint, mint, merge, transfer DAG."""
import argparse
from collections import Counter
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter


NAMES = ("mint_a", "mint_b", "merge", "next")
STAGES = {"mint_a": "mint", "mint_b": "mint", "merge": "merge", "next": "next", "roll": "next"}
HERE = Path(__file__).resolve().parent


def emit_claims(packet, directory):
    """Extract witness-side proposals from raw bytes. Detached verification authenticates them."""
    from fourthgraph.bsv.transaction import Transaction
    from reference import ASSET, decode

    names = NAMES + (("roll",) if "roll" in packet["transactions"] else ())
    txs = {name: Transaction.parse(bytes.fromhex(packet["transactions"][name])) for name in ("anchor", *names)}
    by_id = {tx.txid_wire(): tx for tx in txs.values()}

    def record(tx, vout):
        out = tx.outputs[vout]
        state = decode(out.script, ASSET)
        return {"txid": tx.txid(), "vout": vout, "satoshis": out.value,
                "kind": state.kind if state else 0, "amount": state.amount if state else 0,
                "revision": state.revision if state else 0,
                "owner": state.owner.hex() if state else out.script[1:34].hex()}

    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        tx = txs[name]
        claim = {"stage": STAGES[name], "anchor": txs["anchor"].txid(), "asset": ASSET.hex(),
                 "inputs": [record(by_id[i.txid], i.vout) for i in tx.inputs],
                 "outputs": [record(tx, i) for i in range(len(tx.outputs))]}
        (directory / f"{name}.claim.json").write_text(json.dumps(claim, indent=2) + "\n")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fixed_hex(value, size):
    if not isinstance(value, str) or len(value) != size * 2 or bytes.fromhex(value).hex() != value:
        raise ValueError(f"expected {size} bytes of canonical lowercase hex")
    return value


def object_fields(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON field")
    return obj


def decode(raw):
    return json.loads(raw, object_pairs_hook=object_fields)


@dataclass(frozen=True)
class Slot:
    txid: str
    vout: int
    satoshis: int
    amount: int
    revision: int
    kind: int
    owner: str

    @classmethod
    def parse(cls, record):
        s = cls(**record)
        fixed_hex(s.txid, 32)
        fixed_hex(s.owner, 33)
        require(s.owner[:2] in ("02", "03"), "SEC owner prefix")
        for n, hi in ((s.vout, 2**32-1), (s.satoshis, 2_100_000_000_000_000),
                      (s.amount, 2**64-1), (s.revision, 2**32-1), (s.kind, 2)):
            require(type(n) is int and 0 <= n <= hi, "invalid unsigned slot field")
        return s

    @property
    def point(self):
        return self.txid, self.vout


@dataclass(frozen=True)
class Verified:
    outputs: tuple
    # Keep nullifiers even on warm paths, so two cached parents cannot count a coupon twice.
    spends: frozenset
    producers: frozenset


class LocalReceiver:
    """In-process verified cache scoped to one anchor, asset and locally approved stage VK set."""
    def __init__(self, directory, verifier, anchor, asset, pins):
        self.directory = directory
        self.verifier = verifier
        self.anchor = fixed_hex(anchor, 32)
        self.asset = fixed_hex(asset, 32)
        require(set(pins) == {"mint", "merge", "next"}, "missing stage VK authority")
        self.pins = {s: fixed_hex(d, 32) for s, d in pins.items()}
        self._verified = {}
        self._used_vks = set()
        self.work = Counter()

    def _read(self, name, stage, expected_id):
        # The verified native public witness must be exactly the claim we then link.
        raw = (self.directory / f"{name}.claim.json").read_bytes()
        claim = decode(raw)
        require(set(claim) == {"stage", "anchor", "asset", "inputs", "outputs"}, "local claim fields")
        require((claim["stage"], claim["anchor"], claim["asset"]) == (stage, self.anchor, self.asset),
                "local claim profile mismatch")
        inputs = tuple(Slot.parse(s) for s in claim["inputs"])
        outputs = tuple(Slot.parse(s) for s in claim["outputs"])
        arity = {"mint": (1, 1), "merge": (3, 2), "next": (1, 2)}
        require((len(inputs), len(outputs)) == arity[stage], "local claim arity")
        require(all(s.txid == expected_id and s.vout == j and s.kind == 2 for j, s in enumerate(outputs)),
                "local producer, vout or token kind mismatch")
        proof = (self.directory / f"{name}.proof").read_bytes()
        with TemporaryDirectory() as work:
            packet = Path(work)
            (packet / "claim.json").write_bytes(raw)
            (packet / "proof").write_bytes(proof)
            result = subprocess.run([str(self.verifier), "-mode", "local-verify", "-stage", stage,
                                     "-claim", str(packet / "claim.json"), "-proof", str(packet / "proof"),
                                     "-vk", str(self.directory / f"{stage}.vk"), "-vk-sha256", self.pins[stage]],
                                    text=True, capture_output=True)
            if result.returncode:
                raise ValueError(result.stderr.strip() or result.stdout.strip() or "local proof failed")
        response = decode(result.stdout)
        require(response.get("accepted") is True and response["stage"] == stage, "unexpected verifier verdict")
        self.work.update(proofs=1, proof_bytes=len(proof), claim_json_bytes=len(raw),
                         verifier_s=response["verify_s"])
        if stage not in self._used_vks:
            self._used_vks.add(stage)
            self.work["new_trusted_vk_bytes"] += (self.directory / f"{stage}.vk").stat().st_size
        return inputs, outputs

    def _stage(self, name, txid):
        stage = STAGES[name]
        key = stage, txid
        if key in self._verified:
            self.work["cache_hits"] += 1
            return self._verified[key]

        inputs, outputs = self._read(name, stage, txid)
        parents = []
        if stage == "mint":
            coupon, = inputs
            require(coupon.kind == 1 and coupon.txid == self.anchor and coupon.vout in (0, 1),
                    "mint lacks an approved coupon")
        else:
            sources = {"merge": ("mint_a", "mint_b"), "next": ("merge",), "roll": ("next",)}[name]
            for source, item in zip(sources, inputs[:len(sources)], strict=True):
                require(item.kind == 2, "wrong token input class")
                parent = self._stage(source, item.txid)
                require(item in parent.outputs, "actual consumed outpoint and descriptor differ from parent")
                parents.append(parent)
            if stage == "merge":
                fee = inputs[2]
                require(inputs[0].txid != inputs[1].txid, "merge requires two distinct producers")
                require(fee.kind == 0 and fee.amount == fee.revision == 0 and fee.point == (self.anchor, 2),
                        "ordinary input does not match approved fee slot")

        # Identity for each spent outpoint includes the spender's vin. Identical records
        # across shared history deduplicate; conflicting uses cannot both be accepted.
        history = {entry for p in parents for entry in p.spends}
        history.update((s.point, (txid, vin)) for vin, s in enumerate(inputs))
        require(len(dict(history)) == len(history), "outpoint reused in joined history")
        producers = {t for p in parents for t in p.producers}
        require(txid != self.anchor and txid not in producers, "repeated producer identity")
        checked = Verified(outputs, frozenset(history), frozenset(producers | {txid}))
        self._verified[key] = checked
        return checked

    def receive(self, name, expected):
        require(name in ("merge", "next", "roll"), "requested stage")
        target = Slot.parse(expected)
        before = self.work.copy()
        start = perf_counter()
        checked = self._stage(name, target.txid)
        require(target in checked.outputs, "requested recipient output, quantity or state differs")
        work = self.work - before
        return {"stage": name, "output": asdict(target), "verified_proofs": work["proofs"],
                "proof_bytes_read": work["proof_bytes"], "claim_json_bytes_read": work["claim_json_bytes"],
                "detached_bytes_read": work["proof_bytes"] + work["claim_json_bytes"],
                "new_trusted_vk_bytes": work["new_trusted_vk_bytes"], "crypto_verify_s": work["verifier_s"],
                "cache_hits": work["cache_hits"], "history_transactions": len(checked.producers),
                "wall_s_including_verifier_launches": perf_counter() - start, "ancestor_tx_bytes_read": 0,
                "current_unspent": "unknown", "chain_inclusion": "unknown"}


def compare(directory, request, verifier):
    def session():
        return LocalReceiver(directory, verifier, request["anchor"], request["asset"], request["vk_sha256"])

    cold_next = session().receive("next", request["next"])
    previously_paid = session()
    cold_merge = previously_paid.receive("merge", request["merge"])
    warm_next = previously_paid.receive("next", request["next"])
    require([r["verified_proofs"] for r in (cold_merge, cold_next, warm_next)] == [3, 4, 1],
            "unexpected proof count for bounded graph")
    report = {"cold_merge": cold_merge, "cold_next": cold_next, "warm_next_after_merge": warm_next}
    if "roll" in request:
        cold_roll = session().receive("roll", request["roll"])
        warm_roll = previously_paid.receive("roll", request["roll"])
        require([r["verified_proofs"] for r in (cold_roll, warm_roll)] == [5, 1],
                "unexpected proof count for the repeated one-parent transfer")
        report.update(cold_roll=cold_roll, warm_roll_after_next=warm_roll)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="mode", required=True)
    emit = cmd.add_parser("emit-claims")
    emit.add_argument("packet", type=Path)
    emit.add_argument("directory", type=Path)
    comp = cmd.add_parser("compare", help="verify cold merge, cold next, and next after a verified merge")
    single = cmd.add_parser("receive", help="independently verify one requested output and its local-proof ancestry")
    single.add_argument("--stage", choices=("merge", "next", "roll"), required=True)
    for command in (single, comp):
        command.add_argument("directory", type=Path, help="directory of detached proofs, stage VKs and claims")
        command.add_argument("request", type=Path, help="independently selected VK pins, anchor, asset and output claims")
        command.add_argument("--verifier", type=Path, help="trusted local build of the lab flat Go executable")
    args = parser.parse_args()
    if args.mode == "emit-claims":
        emit_claims(decode(args.packet.read_bytes()), args.directory)
    else:
        request = decode(args.request.read_bytes())
        with TemporaryDirectory() as temp:
            verifier = args.verifier.resolve() if args.verifier else Path(temp) / "verifier"
            if args.verifier is None:
                subprocess.run(["go", "build", "-mod=readonly", "-buildvcs=false", "-o", str(verifier), "."],
                               cwd=HERE / "flat", check=True)
            if args.mode == "compare":
                result = compare(args.directory, request, verifier)
            else:
                session = LocalReceiver(args.directory, verifier, request["anchor"], request["asset"],
                                        request["vk_sha256"])
                result = session.receive(args.stage, request[args.stage])
            print(json.dumps(result, indent=2))
