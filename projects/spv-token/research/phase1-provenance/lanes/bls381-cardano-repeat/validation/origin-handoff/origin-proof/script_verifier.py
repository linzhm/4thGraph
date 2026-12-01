"""Execute a one-Fr gnark BLS12-381 commitment proof and an independently bound payment claim in Script."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

WORK = Path(os.environ.get("SPV_WORKSPACE","/workspace"))
ARCHIVE = Path(os.environ.get("GROTH16_ARCHIVE","/tmp/4thgraph-archive-148"))
sys.path[:0] = [str(ARCHIVE/"projects/groth16/reference"),str(ARCHIVE)]
from bsb22 import CommitmentRelation, CommittedProof, verifier_fields, verifier_lock
from bsb22_short_mimc import R, ROUNDS
from snarkjs_adapter import load_verification_key, point
from verifier import Curve, Host, Proof, unlocking_script
from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm, number, push
from fourthgraph.bsv.transaction import Transaction
from tx_engine import Context, Script

EXPORT = WORK/"spv-token-b-direct-enforced/adapter/export/run.sh"
CARDANO = WORK/"spv-token-recursive-handoff/cardano"
REF = WORK/"4thGraph-provenance/projects/spv-token-provenance-lab/versions/lab-v1/reference.json"
PIN = "a29c4a2aea9c3dcb8a182e9e64210ddc2bc0d6e734f98fa3367a40290af5bf42"
BASE = "2168a82df7f48550665fc3c6fba22c260d7546e6c0e442b0f5b92f161b0e6946"
MERGE = "d4db0827e6a16d9eec3edc7e0011fb0e4b4ef4e134e0e5994b13dc92bfad38af"
ASSET = sha256(b"4thGraph/provenance-lab/test-asset/v1").digest()
RULE = sha256(b"4thGraph/provenance-lab/rules/v1").digest()
MASK = 1 << 128


def require(value,message):
    if not value:
        raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_bytes())


def export_receipt(vk,proof,public,pin):
    """Read canonical, subgroup-checked proof and VK. Native audit verifies the recursive transcript."""
    with TemporaryDirectory(prefix="one-fr-bls-export-") as tmp:
        target=Path(tmp)/"export.json"
        witness=Path(public).resolve()
        raw=witness.read_bytes()
        if len(raw)==32:
            require(int.from_bytes(raw,"big")<R,"noncanonical single public scalar")
            # gnark public-only witness: public count 1, secret count 0, vector length 1 (all BE u32).
            witness=Path(tmp)/"single-fr.public.wtns"
            witness.write_bytes(bytes.fromhex("000000010000000000000001")+raw)
        subprocess.run([str(EXPORT),"-mode","receipt","-n","1","-transcript","recursive","-vk",str(Path(vk).resolve()),
                        "-vk-pin",pin,"-proof",str(Path(proof).resolve()),"-public",str(witness),
                        "-out",str(target)],check=True,stdout=subprocess.DEVNULL)
        doc=read(target)
    require(doc["native_vk_sha256"]==pin and doc["native_recursive_verified"] and doc["transcript"]=="recursive",
            "different verified key or transcript")
    return doc


def verification_parts(doc):
    require(doc["transcript"]=="recursive" and doc["public_and_commitment_committed"]==[[]]
            and len(doc["commitment_keys"])==1 and doc["vk"]["nPublic"]==1,
            "expected one public scalar and a single unindexed commitment")
    original=load_verification_key({**doc["vk"],"nPublic":2})
    base,k1,challenge=original.ic
    curve=Curve(Host())
    key=replace(original,ic=(base,curve.mul_host(k1,MASK),k1,challenge))
    ck=doc["commitment_keys"][0]
    relation=CommitmentRelation(point(ck["G"],twist=True),point(ck["GSigmaNeg"],twist=True))
    return key,relation


def proof_arguments(doc,e):
    """Return only proof witness pushes. The caller's lock must derive canonical high and low."""
    require(type(e) is int and 0<=e<R and doc["public_signals"]==[str(e)],"claimed scalar differs from native proof")
    key,relation=verification_parts(doc)
    p=doc["proof"]
    core=Proof(point(p["pi_a"]),point(p["pi_b"],twist=True),point(p["pi_c"]))
    committed=CommittedProof(core,point(doc["commitment"]),point(doc["commitment_pok"]))
    return unlocking_script(verifier_fields(key,relation,divmod(e,MASK),committed))


def compile_predicate(doc):
    """Consume proof fields and top two Script numbers (hi,lo) derived from one canonical Fr scalar."""
    return verifier_lock(*verification_parts(doc))


def split_scalar():
    # Split a checked nonnegative script number, hi first. Reject E+R aliases.
    return (asm("OP_DUP OP_0")+number(R)+asm("OP_WITHIN OP_VERIFY OP_DUP")+number(MASK)
            +asm("OP_DIV OP_SWAP")+number(MASK)+asm("OP_MOD"))


def halves(data):
    require(len(data)==32,"wrong 32-byte field width")
    return [int.from_bytes(data[i:i+16],"little") for i in (0,16)]


def mimc(words):
    h=0
    for word in words:
        require(type(word) is int and 0<=word<R,"noncanonical Fr word")
        x=word
        for c in ROUNDS:
            x=pow((x+h+c)%R,5,R)
        h=(x+2*h+word)%R
    return h


def mimc_step():
    """Script numbers H, M -> H' using gnark BLS12-381 MiMC, one full 32-byte Fr word."""
    begin=asm("OP_DUP")
    round_code=[]
    for c in ROUNDS:
        round_code.extend([asm("OP_2 OP_PICK OP_ADD"),number(c),asm("OP_ADD"),number(R),
                           asm("OP_MOD OP_DUP OP_DUP OP_MUL OP_DUP OP_MUL OP_MUL"),number(R),asm("OP_MOD")])
    return begin+b"".join(round_code)+asm("OP_ADD OP_SWAP OP_DUP OP_ADD OP_ADD")+number(R)+asm("OP_MOD")


def fixed_claim():
    fixture=read(REF)
    req=read(CARDANO/"mixed-fixture/merge-0.receive.json")
    tx=Transaction.parse(bytes.fromhex(fixture["transactions"]["merge"]))
    anchor=Transaction.parse(bytes.fromhex(fixture["transactions"]["anchor"]))
    require(anchor.txid()==BASE==req["anchor"] and tx.txid()==MERGE==req["txid"] and req["vout"]==0
            and req["asset"]==ASSET.hex(),"unapproved expected payment context")
    out=tx.outputs[0]
    s=out.script
    require(len(s)==119 and s[:7]==b"\x4c\x514GL1\x02" and s[7:39]==RULE and s[39:71]==ASSET
            and s[83:85]==b"\x75\x21" and s[118:]==b"\xac","wrong complete state lock")
    q=int.from_bytes(s[71:79],"little")
    rev=int.from_bytes(s[79:83],"little")
    owner=s[85:118]
    require((q,rev,out.value,owner.hex())==(req["amount"],req["revision"],req["satoshis"],req["owner"]),
            "recipient UTXO differs from selected producer output")
    words=[int.from_bytes(b"4GL1/regtest/BLS381/token/v1","big"),*halves(anchor.txid_wire()),*halves(ASSET),
           *halves(tx.txid_wire()),0,out.value,q,rev,2,owner[0],*halves(owner[1:])]
    raw=tx.serialize()
    serial=out.serialize()
    # This fixed profile pins the full producer hash; compute the selected offset by its parsed vin section.
    prefix_bytes=4+1+sum(len(i.serialize()) for i in tx.inputs)+1
    require(len(tx.inputs)<253 and len(tx.outputs)<253 and raw[prefix_bytes:prefix_bytes+len(serial)]==serial,
            "selected output wire offset differs")
    # The expected outpoint and output bytes come from the receiver and checked producer.
    # The lock accepts the producer raw only when double-SHA, exact location and complete TxOut match.
    parse=asm("OP_DUP OP_HASH256")+push(tx.txid_wire())+asm("OP_EQUALVERIFY")
    parse+=asm("OP_DUP")+number(prefix_bytes)+number(len(serial))+asm("OP_SUBSTR")+push(serial)+asm("OP_EQUALVERIFY")
    lock_start=prefix_bytes+9
    require(len(serial)==128 and serial[8]==119,"expected canonical fixed 119-byte historical output guard")

    def uword(offset,width,from_txid=False):
        data=asm("OP_OVER")
        if from_txid:
            data+=asm("OP_HASH256")
        return data+number(offset)+number(width)+asm("OP_SUBSTR")+push(b"\x00")+asm("OP_CAT OP_BIN2NUM")

    # Stack is [proof fields..., raw producer, H]. Read asset, txid and fields from that actual wire.
    # Only domain, approved anchor and this explicitly selected vout are constants.
    source_words=[number(words[0]),number(words[1]),number(words[2]),
                  uword(lock_start+39,16),uword(lock_start+55,16),uword(0,16,True),uword(16,16,True),
                  number(0),uword(prefix_bytes,8),uword(lock_start+71,8),uword(lock_start+79,4),
                  uword(lock_start+6,1),uword(lock_start+85,1),uword(lock_start+86,16),uword(lock_start+102,16)]
    step=mimc_step()
    calc=asm("OP_0")+b"".join(word+step for word in source_words)+asm("OP_NIP")+split_scalar()
    return tx,req,words,parse,calc


def evaluate(witness,lock):
    vm=Context(script=Script(witness),lock_script=Script(lock),tx_version=2)
    ok=vm.evaluate(quiet=True)
    return bool(ok and vm.get_stack().size()==1 and vm.get_altstack().size()==0)


def run(args):
    require(chain_metadata()["commit"]==CONTEXT_PIN,"unexpected VM")
    tx,req,words,parse,calc=fixed_claim()
    e=mimc(words)
    doc=export_receipt(args.vk,args.proof,args.public,args.vk_pin)
    require(doc["public_signals"]==[str(e)],"dynamic MiMC digest of selected opening differs from proof")
    begin=process_time()
    core=compile_predicate(doc)
    compiled=process_time()-begin
    proof=proof_arguments(doc,e)
    hi,lo=divmod(e,MASK)
    # Keep the compiled source-stage lock separate so integration can supply a different approved E derivation.
    scalar_clean=number(lo)+asm("OP_EQUALVERIFY")+number(hi)+asm("OP_NUMEQUAL")
    require(evaluate(push(tx.serialize()),parse+calc+scalar_clean),"Script MiMC derivation disagrees")
    lock=parse+calc+core
    witness=proof+push(tx.serialize())
    cpu,wall=[],[]
    for _ in range(args.samples):
        c,t=process_time(),perf_counter()
        require(evaluate(witness,lock),"matched selected UTXO proof rejected")
        cpu.append(process_time()-c);wall.append(perf_counter()-t)
    # Inert receiver-side mismatches only; never build or sign a spend.
    swapped_vout=list(words);swapped_vout[7]=1
    other=mimc(swapped_vout)
    require(other!=e and not evaluate(proof,number(other)+split_scalar()+core),"proof accepted another selected vout")
    guardcheck=parse+asm("OP_DROP OP_1")
    require(evaluate(push(tx.serialize()),guardcheck),"producer guard positive failed")
    require(not evaluate(push(tx.serialize()+b"\0"),guardcheck),"incorrect producer wire accepted")
    require(not evaluate(number(e+R),split_scalar()+asm("OP_2DROP OP_1")),"noncanonical Fr alias accepted")
    # The ForkID adapter uses this stack location for its validated native preimage.
    marker=b"pending forkid preimage"
    sentinel=push(marker)+asm("OP_TOALTSTACK")+lock+asm("OP_VERIFY OP_FROMALTSTACK")+push(marker)+asm("OP_EQUAL")
    require(evaluate(witness,sentinel),"proof predicate damaged ambient alternate stack")
    return {"scope":"pinned Script predicate for a fixed historical receiver claim; no new transaction or UTXO admission",
            "producer_txid":tx.txid(),"selected_vout":req["vout"],"selected_satoshis":req["satoshis"],
            "token_units":req["amount"],"approved_vk_sha256":args.vk_pin,"native_proof_sha256":doc["native_proof_sha256"],
            "chain_gang":CONTEXT_PIN,"native_recursive_transcript_verified":True,"public_E":str(e),
            "signed_producer_wire_bytes":len(tx.serialize()),"native_proof_bytes":Path(args.proof).stat().st_size,
            "assert_outpoint_and_complete_output_bytes":len(parse),"mimc_and_split_script_bytes":len(calc),
            "predicate_bytes":len(core),"predicate_sha256":sha256(core).hexdigest(),"combined_lock_bytes":len(lock),
            "proof_pushes_bytes":len(proof),"complete_witness_bytes":len(witness),"samples":args.samples,
            "compile_cpu_s":round(compiled,6),"median_verify_cpu_s":round(median(cpu),6),
            "median_verify_wall_s":round(median(wall),6),"matched":True,"changed_vout_rejected":True,
            "changed_raw_producer_rejected":True,"noncanonical_public_alias_rejected":True,
            "ambient_altstack_preserved":True}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--vk",type=Path,default=Path("/tmp/spv-cardano-join/receipt/join.vk"))
    p.add_argument("--vk-pin",default=PIN)
    p.add_argument("--proof",type=Path,default=CARDANO/"merge0/merge0.proof")
    p.add_argument("--public",type=Path,default=CARDANO/"merge0/merge0.public.wtns")
    p.add_argument("--samples",type=int,choices=range(1,10),default=3)
    print(json.dumps(run(p.parse_args()),indent=2))
