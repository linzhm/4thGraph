"""Check a standard R1CS opening of a mined 1→1 parent, using the Python/Metal SHA witness."""

import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path
from struct import unpack_from
import subprocess
from time import perf_counter

from field import R
from prepared_batch_opening import DOMAIN, statement_bytes
from regtest_support import save
from route_d_batch import (OWNER_OFFSET, POLICY_OFFSET, QUANTITY_OFFSET, TOKEN_SIZE, flexible_settlement_lock,
                           policy_digest, token_output, token_state)
from run_route_d_batch_regtest import receive
from shared.transaction import amount, compact, hash256
from spv_payment import RegtestHeaderChain
from spv_regtest import read_packet
from split_witness import SplitLayout, WireAssignments, sha_traces, sha_wires
from statement import public_inputs
from witness_file import write_witness


def circuit_source(unlock_lengths, include):
    """Specialize only the two canonical CompactSize lengths, never the private bytes."""
    if len(unlock_lengths) != 2:
        raise ValueError("expected the preparation and one token input")
    fixed = {4: 2, **dict.fromkeys(range(37, 41), 0)}  # Vin zero spends preparation vout zero.
    cursor = 5
    for width in unlock_lengths:
        length = compact(width)
        cursor += 36
        fixed.update(enumerate(length, cursor))
        cursor += len(length) + width + 4
    prefix = b"\x01" + amount(1000) + compact(TOKEN_SIZE)
    fixed.update(enumerate(prefix, cursor))
    script = cursor + len(prefix)
    template = token_output(bytes(32), 1, b"\x02" + bytes(32)).script
    variable = (set(range(QUANTITY_OFFSET, QUANTITY_OFFSET+8)) | set(range(POLICY_OFFSET, POLICY_OFFSET+32))
                | set(range(OWNER_OFFSET, OWNER_OFFSET+33)))
    fixed.update((script+i, value) for i, value in enumerate(template) if i not in variable)
    length = script + len(template) + 4
    domain = ",".join(map(str, DOMAIN))
    rules = "\n".join(f"    raw[{i}] === {value};" for i, value in sorted(fixed.items()))
    return f'''pragma circom 2.2.3;
include "{include}";

template ParentOpening() {{
    signal input raw[{length}];
    signal input payload[144];
    signal input digestHigh;
    signal input digestLow;
    var domain[{len(DOMAIN)}] = [{domain}];
    component claim = StatementDigest(domain, {len(DOMAIN)}, 144);
    claim.payload <== payload;
    claim.digestHigh <== digestHigh;
    claim.digestLow <== digestLow;
    component parent = Hash256Bytes({length});
    parent.data <== raw;
    for (var i=0; i<32; i++) {{
        parent.digest[i] === payload[64+i];
        raw[{script + POLICY_OFFSET}+i] === payload[32+i];
    }}
    for (var i=0; i<4; i++) payload[96+i] === 0;
    for (var i=0; i<36; i++) raw[5+i] === payload[100+i];
    var quantity = 0;
    for (var i=0; i<8; i++) {{
        raw[{script + QUANTITY_OFFSET}+i] === payload[136+i];
        quantity += payload[136+i] * (1 << (8*i));
    }}
    signal inverse <-- quantity == 0 ? 0 : 1 / quantity;
    quantity * inverse === 1;
    (raw[{script + OWNER_OFFSET}]-2)*(raw[{script + OWNER_OFFSET}]-3) === 0;
{rules}
}}
component main {{public [digestHigh, digestLow]}} = ParentOpening();
'''


def witness(layout, raw, statement):
    wires = WireAssignments(layout)
    hi, lo = public_inputs(statement)
    wires.put("main.digestHigh", hi)
    wires.put("main.digestLow", lo)
    payload = statement[len(DOMAIN):]
    wires.vector("main.payload", payload)
    wires.vector("main.raw", raw)
    wires.put("main.inverse", pow(int.from_bytes(payload[-8:], "little"), -1, R))
    names = ("main.parent", "main.claim.digest")
    messages = [part for data in (raw, statement) for part in (data, sha256(data).digest())]
    traces = sha_traces(layout.device, layout.sha_pipeline, messages)
    for i, (name, data) in enumerate(zip(names, (raw, statement), strict=True)):
        wires.vector(name + ".data", data)
        wires.vector(name + ".digest", hash256(data))
        for j, subname in enumerate(("first", "second")):
            sha_wires(wires, name + "." + subname, messages[2*i+j], traces[2*i+j])
    return wires.finish()


def check_rows(path, values, *, scalar_modulus=R, public_inputs_count=2):
    """Stream Circom's sparse field triples and check every A(w) B(w) = C(w)."""
    with path.open("rb", buffering=4 << 20) as stream:
        if stream.read(8) != b"r1cs\x01\0\0\0":
            raise ValueError("expected a standard R1CS v1")
        count = int.from_bytes(stream.read(4), "little")
        sections = {}
        for _ in range(count):
            kind, size = unpack_from("<IQ", stream.read(12))
            sections[kind] = stream.tell(), size
            stream.seek(size, 1)
        stream.seek(sections[1][0])
        width, modulus, wires, outputs, inputs, _, _, rows = unpack_from("<I32sIIIIQI", stream.read(sections[1][1]))
        if ((width, int.from_bytes(modulus, "little"), wires, outputs+inputs)
                != (32, scalar_modulus, len(values), public_inputs_count)):
            raise ValueError("different R1CS witness or scalar field")
        stream.seek(sections[2][0])
        for row in range(rows):
            evaluated = []
            for _ in range(3):
                terms = int.from_bytes(stream.read(4), "little")
                data = stream.read(36*terms)
                value = sum(values[unpack_from("<I", data, i)[0]] * int.from_bytes(data[i+4:i+36], "little")
                            for i in range(0, 36*terms, 36))
                evaluated.append(value)
            a, b, c = evaluated
            if (a*b-c) % scalar_modulus:
                raise ValueError(f"unsatisfied R1CS row {row}")
        start, size = sections[2]
        if stream.tell() != start + size:
            raise ValueError("invalid constraint section length")
        return rows


def confirmed_opening(receipts):
    """Build the claim from the confirmed successor's vin and independently pinned policy."""
    pins = json.loads((receipts / "recipient.json").read_text())
    with lzma.open(receipts / "packets.json.xz", "rt") as archive:
        packets = json.load(archive)
    chain = RegtestHeaderChain(tuple(map(bytes.fromhex, packets["headers"])))
    if hash256(chain.headers[-1])[::-1].hex() != pins["adopted_tip"]:
        raise ValueError("different regtest head")
    root, digest = bytes.fromhex(pins["issuance_root_txid"])[::-1], bytes.fromhex(pins["policy_digest"])
    lock = flexible_settlement_lock(root)
    if policy_digest(lock) != digest:
        raise ValueError("wrong pinned policy")
    verified = []
    for label in ("alice-to-bob", "bob-to-carol"):
        packet, *direct = [read_packet(chain, item) for item in packets["payments"][label]]
        actual, _ = packet.open(chain)
        units, owner = token_state(actual.outputs[0], digest)
        verified.append(receive(chain, packet, direct, actual.txid(), 0, units, owner, lock, flexible=True))
    paid, spent = verified
    if len(spent.transaction.inputs) != 2 or spent.transaction.inputs[1].outpoint() != paid.outpoint:
        raise ValueError("different successor token input")
    payment = paid.transaction
    units, _ = token_state(payment.outputs[0], digest)
    source = payment.inputs[0].outpoint()
    statement = statement_bytes(root, digest, spent.transaction.inputs[1].outpoint(), source, units)
    link = {"successor_txid": spent.transaction.txid(), "successor_vin": 1,
            "token_outpoint_wire": paid.outpoint.hex(), "preparation_outpoint_wire": source.hex()}
    return payment, units, statement, link


def main():
    import wgpu
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipts", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    payment, units, statement, link = confirmed_opening(args.receipts)
    raw = payment.serialize()
    source = args.out / "opening.circom"
    relation = Path(__file__).resolve().parents[1] / "circuits/statement_digest.circom"
    widths = [len(txin.script) for txin in payment.inputs]
    source.write_text(circuit_source(widths, relation))
    subprocess.run(["circom", str(source.resolve()), "--prime", "bls12381", "--O1", "--sym", "--r1cs",
                    "-o", str(args.out.resolve())], check=True)
    adapter = wgpu.gpu.request_adapter_sync(power_preference="high-performance")
    if adapter.info["backend_type"] != "Metal" or adapter.info["adapter_type"] == "CPU":
        raise RuntimeError("hardware Metal required")
    started = perf_counter()
    layout = SplitLayout(args.out / "opening.sym", adapter.request_device_sync())
    setup_seconds = perf_counter() - started
    started = perf_counter()
    values = witness(layout, raw, statement)
    path = args.out / "opening.wtns"
    write_witness(path, values)
    witness_seconds = perf_counter() - started
    r1cs = args.out / "opening.r1cs"
    rows = check_rows(r1cs, values)
    rejected = {}
    for label, field in (("different_parent_txid", 64), ("different_selected_vout", 96),
                         ("different_preparation_txid", 100), ("different_quantity", 136)):
        changed = bytearray(statement)
        changed[len(DOMAIN) + field] ^= 1
        # Recompute the public digest and both SHA traces for the changed claim.
        candidate = witness(layout, raw, bytes(changed))
        try:
            check_rows(r1cs, candidate)
        except ValueError as failure:
            if not str(failure).startswith("unsatisfied R1CS row "):
                raise
            rejected[label] = str(failure)
        else:
            raise AssertionError(f"R1CS accepted {label}")
    save(args.out / "summary.json", {"scope": "bounded direct parent R1CS and WTNS, before Groth16 setup and on-chain proof",
         "txid": payment.txid(), "selected_vout": 0, "units": units, "raw_bytes": len(raw),
         "unlock_lengths": widths, "public_statement": statement.hex(), "public_signals": list(map(str, public_inputs(statement))),
         "confirmed_link": link, "negative_claims": rejected, "r1cs_checked_rows": rows,
         "required_power": (rows + 2).bit_length(), "wires": len(values),
         "gpu_bit_wires": layout.bit_count, "layout_seconds": setup_seconds, "witness_with_write_seconds": witness_seconds,
         "device": adapter.info["device"], "r1cs_sha256": sha256(r1cs.read_bytes()).hexdigest(),
         "wtns_sha256": sha256(path.read_bytes()).hexdigest()})


if __name__ == "__main__":
    main()
