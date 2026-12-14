"""Static cost of full-byte hashing, no circuit generation, setup or proof."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

from check_claim_abi import FIXTURE, vectors
from claim_abi import lineage_bytes

SHA = Path(__file__).resolve().parents[3] / "apps/charter/projects/groth16/circuits/sha256_bytes.circom"
SOURCE = "503a2ad882a6191a3e0bae2ea21c369735c1e6bca9de205d6688e1451c88b9ed"
# sha256_bytes.circom:68-80, 86-90, 99-125, 141-145. Count both
# products of every sigma bit before constant folding, even shifted zeros.
# Assume Unsigned(w) uses one Boolean product per bit. Exclude linear rows.
COMPRESS = 48*(2*64 + 34) + 8*32 + 64*(2*64 + 3*32 + 2*35) + 8*33


def cost(length, double=True):
    blocks = (length + 72)//64 + int(double)
    # Input byte decomposition and eight output words for each SHA pass.
    return blocks, blocks*COMPRESS + 8*length + 256 + int(double)*512


def wire(raw):
    return sha256(sha256(raw).digest()).digest()


def main():
    if sha256(SHA.read_bytes()).hexdigest() != SOURCE:
        raise ValueError("review the SHA circuit before reusing the estimate")
    print("Unsigned include beside SHA:", SHA.with_name("mimo_relation.circom").is_file())
    print("modeled products per compression", COMPRESS)
    pins = json.loads(FIXTURE.read_text())
    for name, rows, claim, _, result in vectors():
        public = lineage_bytes(result)
        assert public.hex() == pins[name]["public_hex"] and len(rows) == 14
        raw = [t.serialize() for t in rows]
        assert sum(map(len, raw)) == pins[name]["history_bytes"]
        # First required edge. SHA bytes in wire order, u32LE index.
        assert wire(raw[0]) + bytes(4) == public[8:44] == rows[1].inputs[0].outpoint()
        assert wire(raw[1]) == rows[2].inputs[0].txid
        assert wire(raw[-1]) + bytes(4) == public[115:151] == claim.inputs[0].outpoint()
        state = rows[-1].outputs[0].serialize()
        assert sha256(state).digest() == public[151:183]
        copied = replace(rows[-1], inputs=(replace(rows[-1].inputs[0], txid=b"X"*32), *rows[-1].inputs[1:]))
        assert copied.outputs[0].serialize() == state
        assert wire(copied.serialize()) != public[115:147]
        assert copied.inputs[0].txid != wire(raw[7]) == rows[-1].inputs[0].txid
        for label, group in (("root", raw[:1]), ("first expansion", raw[1:2]),
                             ("all txids", raw), ("state", [state])):
            budget = [cost(len(t), label != "state") for t in group]
            print(name, label, "bytes", sum(map(len, group)), "blocks", sum(x for x,_ in budget),
                  "estimated products", sum(y for _,y in budget))


if __name__ == "__main__":
    main()
