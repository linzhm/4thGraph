"""Open the archived 494-byte payment, in-order, from its actual producer transactions."""
import hashlib
import io
import json
import os
from pathlib import Path

D = Path(os.environ["ORIGIN_CARDANO"])
LAB = Path(os.environ["ORIGIN_LAB"])
archive = json.loads((LAB / "versions/lab-v1/reference.json").read_text())
raws = {name: bytes.fromhex(raw) for name, raw in archive["transactions"].items()}
RULE = hashlib.sha256(b"4thGraph/provenance-lab/rules/v1").digest()
ASSET = hashlib.sha256(b"4thGraph/provenance-lab/test-asset/v1").digest()
BASE = "2168a82df7f48550665fc3c6fba22c260d7546e6c0e442b0f5b92f161b0e6946"
EXPECTED_CURRENT = "505938894bc68b7f7b4d939dc4189d2a0ea1417408ddd4cff41b815904ec7db2"

def require(check):
    if not check:
        raise ValueError("wire or policy mismatch")

def h256(x):
    return hashlib.sha256(hashlib.sha256(x).digest()).digest()

def parse(buf):
    src = io.BytesIO(buf)
    def read(n):
        b = src.read(n)
        require(len(b) == n)
        return b
    def compact():
        v = read(1)[0]
        if v < 253:
            return v
        w = {253:2,254:4,255:8}[v]
        n = int.from_bytes(read(w), "little")
        require(n >= {2:253,4:65536,8:2**32}[w])
        return n
    version, inputs = read(4), []
    for _ in range(compact()):
        txid, vout = read(32), int.from_bytes(read(4), "little")
        unlock = read(compact())
        seq = read(4)
        inputs.append((txid, vout))
    outputs = []
    for _ in range(compact()):
        sats = int.from_bytes(read(8),"little")
        outputs.append((sats, read(compact())))
    locktime=read(4)
    require(src.read()==b"")
    return inputs,outputs

def halves(b):
    require(len(b)==32)
    return [int.from_bytes(b[:16],"little"),int.from_bytes(b[16:],"little")]

def record(vout, out):
    sats,script=out
    require(len(script)==119 and script[:7]==b"\x4c\x514GL1\x02" and script[7:39]==RULE and script[39:71]==ASSET)
    require(script[83:85]==b"\x75\x21" and script[-1:]==b"\xac")
    q=int.from_bytes(script[71:79],"little")
    revision=int.from_bytes(script[79:83],"little")
    owner=script[85:118]
    require(owner[0] in (2,3))
    p=2**256-2**32-977
    x=int.from_bytes(owner[1:],"big")
    require(x<p)
    square=(pow(x,3,p)+7)%p
    require((square==0 and owner[0]==2) or pow(square,(p-1)//2,p)==1)
    return [vout,sats,q,revision,2,owner[0],*halves(owner[1:])]

def main():
    raw=(D/"mixed-fixture"/"join.bin").read_bytes()
    require(h256(raw)[::-1].hex()==EXPECTED_CURRENT and len(raw)==494)
    require(h256(raws["anchor"])[::-1].hex()==BASE)
    known={h256(raws[k]):parse(raws[k])[1] for k in ("merge","next")}
    ins,outs=parse(raw)
    require(len(ins)==len(outs)==2 and ins[0][0]!=ins[1][0])
    inputs=[[*halves(txid),*record(v,known[txid][v])] for txid,v in ins]
    outputs=[record(i,out) for i,out in enumerate(outs)]
    opened=dict(Context=[*halves(h256(raws["anchor"])),*halves(ASSET)], Inputs=inputs,Outputs=outputs)
    # Preserve large field values when exchanging JSON with Go.
    print(json.dumps({k:[[str(w) for w in r] for r in v] if k!="Context" else list(map(str,v)) for k,v in opened.items()}))
if __name__=="__main__":
    main()
