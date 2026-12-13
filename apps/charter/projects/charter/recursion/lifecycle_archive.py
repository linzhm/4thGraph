"""Replay the independent-node Two-Slot Lifecycle archive."""

from hashlib import sha256
import json
import lzma

from burn_receipt import BurnReceipt
from prepared_lifecycle import Policy
from prepared_lifecycle_wire import BURN, MINT, State
from snarkjs_adapter import load_verification_key
from spv_payment import RegtestHeaderChain, read_packet
from statement import AssetDescriptor


ACTIONS = ("mint-300", "mint-200", "mint-150", "alice-to-bob", "bob-to-carol",
           "freeze-carol", "unfreeze-carol", "partial-burn", "full-burn")


def replay_results(out):
    report = json.loads((out / "summary.json").read_text())
    data = report["asset"].copy()
    for name in ("issuance_outpoint", "reserve_asset", "policy_id"):
        data[name] = bytes.fromhex(data[name])
    asset = AssetDescriptor(**data)
    artifact = json.loads((out / "mint-300-proof.json").read_text())
    layout = report.get("layout", "shared" if report.get("share_funding_fragments") else "prefix")
    policy = Policy(asset, load_verification_key(artifact),
                    bytes.fromhex(report["issuer"]), bytes.fromhex(report["manager"]), layout=layout)
    if (artifact["verifying_key_sha256"] != report["key_sha256"]
            or sha256(policy.verifier).hexdigest() != report["verifier_lock_sha256"]):
        raise ValueError("replayed lifecycle policy disagrees with the test deployment")
    with (out / "packets.json.xz").open("rb") as encoded, lzma.open(encoded, "rt") as stream:
        archive = json.load(stream)
    headers = tuple(bytes.fromhex(header) for header in archive["headers"])
    bob = None
    for name in ACTIONS:
        item = archive["actions"][name]
        chain = RegtestHeaderChain(headers[:item["tip"]+1])
        packet = read_packet(chain, item["payment"])
        parents = tuple(read_packet(chain, value) for value in item["parents"])
        txid = bytes.fromhex(report["transactions"][name]["txid"])[::-1]
        row = report["actions"][name]
        if row["action"] == BURN:
            burn = next(x for x in report["releases"] if x["burn_txid"] == txid[::-1].hex())
            # The configured local reserve recipient is independently recorded by the BSV proof output.
            tx, _ = packet.open(chain)
            expected = BurnReceipt.parse(tx.outputs[2])
            if expected.asset_id != asset.asset_id() or expected.reserve_domain != asset.reserve_domain:
                raise ValueError("burn outside the pinned reserve policy")
            if expected.quantity != burn["quantity"] or expected.recipient.hex() != report["evm"]["recipient"]:
                raise ValueError("different recorded burn quantity or recipient")
            position, output = 2, expected.output()
        else:
            position = 1 if row["action"] == MINT else 0
            output = State.parse(bytes.fromhex(row["authorized_outputs"][position])).output(policy.digest)
        received = policy.receive(chain, packet, parents, txid, position, output)
        if name == "alice-to-bob":
            bob = received.outpoint
        if name == "bob-to-carol" and received.transaction.inputs[2].outpoint() != bob:
            raise ValueError("Bob did not spend the independently accepted receipt")
        yield name, received
