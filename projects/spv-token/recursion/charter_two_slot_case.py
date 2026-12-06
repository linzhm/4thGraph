"""Pinned Charter rc.5 Two-Slot template and its archived reference output."""

from hashlib import sha256
from importlib.util import find_spec
import json
import lzma

from shared.token_foundry import Adapter, AdapterPin, Operation, Phase
from shared.transaction import Transaction, blob


ARCHIVE_SHA256 = "23cc1864a2e46a2fcbe0729bccc235016e898c96596b4f83b4c39c39eca06c94"
SUMMARY_SHA256 = "069adeab88eb48da47e07b02aeae89a6dfb6995b0b643d69c51705a3ddb43d74"
TWO_SLOT_PIN = AdapterPin(
    "spv-token",
    "b4ff9132bee486f08c1859cc68325aace098adfcf8cb5fb1176df3b474cafc8f",
    "596b616b212e040952123d45796c2013b9be76135325ea571fc9de870f26de0d",
)
OUTPOINT = "3a0bc89c359c6938096aac476398a0cbecb639c92ea0add9eb09e83899981fe8:1"
OUTPUT_SHA256 = "9361865384d24b8062c1b8a4dde8011ff88b733952bf50ef2636ad866a24f499"
COMPANION_TXID = "00fbe13c74a640e68657def14f56ae2e86a4acc19fbe0620ce1d8c76a96c20f1"

BUILD = (Operation.BUILD_LOCK, Phase.PREPARE)
RECOGNIZE = (Operation.RECOGNIZE, Phase.VALIDATE)


def approved_bytes(path, expected, label):
    return checked_bytes(path.read_bytes(), expected, label)


def checked_bytes(raw, expected, label):
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"unapproved Charter {label} digest")
    return raw


def two_slot_template_probe(archive):
    spec = find_spec("prepared_lifecycle_wire")
    if spec is None or spec.origin is None or spec.loader is None:
        raise ImportError("add Charter's rc.5 recursion and reference modules to PYTHONPATH")
    checked_bytes(spec.loader.get_data(spec.origin), TWO_SLOT_PIN.artifact_sha256, "wire codec")
    from prepared_lifecycle_wire import State, read_state

    report = json.loads(approved_bytes(archive / "summary.json", SUMMARY_SHA256, "summary"))
    packets = approved_bytes(archive / "packets.json.xz", ARCHIVE_SHA256, "packet archive")
    mint = json.loads(lzma.decompress(packets))["actions"]["mint-300"]
    tx = Transaction.parse(bytes.fromhex(mint["payment"]["raw"]))
    companion = Transaction.parse(bytes.fromhex(mint["parents"][0]["raw"]))
    if (companion.txid() != COMPANION_TXID or tx.inputs[0].txid != companion.txid_wire()
            or tx.inputs[0].vout != 0):
        raise ValueError("Charter archive does not bind the approved verifier companion")
    policy = sha256(blob(companion.outputs[0].script)).digest()
    if policy.hex() != TWO_SLOT_PIN.profile_sha256:
        raise ValueError("unapproved Charter Two-Slot policy")
    output = tx.outputs[1]
    if (f"{tx.txid()}:1" != OUTPOINT or tx.txid() != report["transactions"]["mint-300"]["txid"]
            or sha256(output.serialize()).hexdigest() != OUTPUT_SHA256):
        raise ValueError("Charter archive does not bind the approved output")
    expected_state = report["actions"]["mint-300"]["authorized_outputs"][1]

    def build(request):
        try:
            lock = State.parse(bytes.fromhex(request["parameters"])).output(policy)
        except ValueError as error:
            return {"status": "InvalidParameters", "detail": str(error)}
        return {"status": "Built", "lock": lock.script.hex(), "txout": lock.serialize().hex()}

    def recognize(request):
        try:
            state = read_state(request["output"], policy)
        except ValueError as error:
            return {"status": "NoMatch", "detail": str(error)}
        return {"status": "Match", "parameters": state.encode().hex()}

    adapter = Adapter(TWO_SLOT_PIN, TWO_SLOT_PIN, {BUILD: build, RECOGNIZE: recognize})
    cases = {
        BUILD: ({"parameters": expected_state},
                {"status": "Built", "lock": output.script.hex(), "txout": output.serialize().hex()}),
        RECOGNIZE: ({"output": output}, {"status": "Match", "parameters": expected_state}),
    }
    evidence = {"profile": "prepared-lifecycle", "outpoint": OUTPOINT, "output_sha256": OUTPUT_SHA256,
                "archive_sha256": ARCHIVE_SHA256, "summary_sha256": SUMMARY_SHA256}
    return adapter, cases, evidence
