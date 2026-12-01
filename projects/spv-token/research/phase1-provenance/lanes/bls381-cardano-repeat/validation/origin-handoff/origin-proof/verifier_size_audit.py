"""A/B native Script compiler switches on one unchanged Origin key, proof, and recipient statement."""
from argparse import ArgumentParser
from dataclasses import dataclass
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
from statistics import median
from time import process_time
from types import FunctionType

from script_verifier import (WORK, CONTEXT_PIN, chain_metadata, compile_predicate, export_receipt, proof_arguments,
                             verification_parts, evaluate, number, require, R)
from bsb22_short_mimc import BLOCK_BITS, commitment_challenge
from bsb22_pedersen import require_knowledge, _miller_product
from public_inputs import require_affine_msm
from verifier import locking_script, Host, Tower
from snarkjs_adapter import point

ROOT = Path(__file__).resolve().parent
PIN = "58de71f9a8977ed77ae3678961a54ef66f1a51d65f7b1324f4c23e072ec4be59"
source = WORK/"spv-token-route-slim/pairing/probe.py"
loader = importlib.util.spec_from_file_location("comparable_simultaneous",source)
pairing = importlib.util.module_from_spec(loader)
loader.loader.exec_module(pairing)
# Private function globals: leave the archived compiler, libraries, and measured deployment unchanged.
shared_knowledge = FunctionType(require_knowledge.__code__,{**require_knowledge.__globals__,
                               "_miller_product":pairing.simultaneous},name="shared_knowledge")


@dataclass(frozen=True)
class AuditRelation:
    generator: tuple
    sigma_neg: tuple
    simultaneous: bool
    window: int

    def __call__(self, p, ic, high, low, claimed_x, claimed_y):
        a,high_base,low_base,cbase=ic
        commitment=tuple(p.wire_field() for _ in range(2))
        proof=tuple(p.wire_field() for _ in range(2))
        residue=tuple(tuple(p.wire_field() for _ in range(2)) for _ in range(6))
        p.mark("knowledge")
        knowledge=shared_knowledge if self.simultaneous else require_knowledge
        knowledge(p,commitment,proof,residue,self.generator,self.sigma_neg)
        p.mark("transcript")
        challenge=commitment_challenge(p,commitment)
        p.mark("msm")
        return require_affine_msm(p,a,((high,high_base,128),(low,low_base,128),(challenge,cbase,BLOCK_BITS)),
                                  claimed_x,claimed_y,checked_offset=commitment,window_bits=self.window)


def optimized_predicate(exported_doc,window_bits=2):
    """Compile the measured small Origin predicate for a pre-approved key-only or verified export."""
    require(window_bits in (1,2,3),"unsupported public MSM window")
    key,ped=verification_parts(exported_doc)
    relation=AuditRelation(ped.generator,ped.sigma_neg,True,window_bits)
    return locking_script(key,None,projective_g1=True,projective_g2=True,reuse_constants=True,
                          compact_arithmetic=True,input_relation=relation)[0]


def literal_stats(code):
    """Count serialized literal pushes, omitting opcodes and their encoded lengths."""
    seen={}
    pos=0
    while pos<len(code):
        op=code[pos];pos+=1
        if 1<=op<=75:
            size=op
        elif 76<=op<=78:
            width=1<<(op-76)
            size=int.from_bytes(code[pos:pos+width],"little");pos+=width
        else:
            continue
        end=pos+size
        require(end<=len(code),"truncated script")
        if size>=32:
            datum=code[pos:end]
            seen[datum]=seen.get(datum,0)+1
        pos=end
    return {"long_push_payload_bytes":sum(len(k)*v for k,v in seen.items()),
            "repeated_long_push_payload_bytes":sum((v-1)*len(k) for k,v in seen.items()),
            "distinct_long_literals":len(seen)}


def profile(pin, cases):
    d=ROOT/"results"
    require(chain_metadata()["commit"]==CONTEXT_PIN,"wrong VM")
    doc=export_receipt(d/"origin.vk",d/"origin.proof",d/"origin.public",pin)
    e=int.from_bytes((d/"origin.public").read_bytes(),"big")
    key,ordinary=verification_parts(doc)
    matched=proof_arguments(doc,e)
    def make_args(s):
        hi,lo=divmod(s,1<<128)
        return matched+number(hi)+number(lo)
    witness,wrong=make_args(e),make_args((e+1)%R)
    args=(point(doc["commitment"]),point(doc["commitment_pok"]),ordinary.generator,ordinary.sigma_neg)
    require(_miller_product(Tower(Host()),*args)==pairing.simultaneous(Tower(Host()),*args),
            "Miller values differ on this native receipt")
    active=compile_predicate(doc)
    rows=[]
    for compact,shared,window in cases:
        relation=AuditRelation(ordinary.generator,ordinary.sigma_neg,shared,window)
        lock,sections,peak=locking_script(key,None,projective_g1=True,projective_g2=True,reuse_constants=True,
                                          compact_arithmetic=compact,input_relation=relation)
        if (compact,shared,window)==(False,False,1):
            require(active==lock,"instrumentation changed active deployed predicate")
        times=[]
        for _ in range(3):
            t=process_time()
            require(evaluate(witness,lock),"matched proof rejected")
            times.append(process_time()-t)
        require(not evaluate(wrong,lock),"changed scalar accepted")
        cuts=[("prologue",0),*sections.items(),("end",len(lock))]
        parts={stage:next_start-start for (stage,start),(_,next_start) in zip(cuts,cuts[1:])}
        rows.append({"compact_arithmetic":compact,"simultaneous_knowledge_miller":shared,"msm_window_bits":window,
                     "lock_bytes":len(lock),"saved_bytes_vs_deployed":len(active)-len(lock),
                     "peak_compiler_items":peak,"median_cpu_ms":round(median(times)*1000,3),
                     "sections_bytes":parts,"literals":literal_stats(lock),"lock_sha256":sha256(lock).hexdigest(),
                     "matched":True,"wrong_scalar_rejected":True,"witness_bytes_including_two_public_limbs":len(witness)})
    return {"scope":"predicate only, same genuine Origin proof/VK and witness; no new transaction or admission",
            "vk_sha256":pin,"proof_sha256":doc["native_proof_sha256"],"chain_gang":CONTEXT_PIN,
            "active_projective_g1_g2":True,"active_fused_residue":True,"active_join_lines":True,
            "active_large_constants_pooled":True,"native_fixed_pair_products_equal":True,"cases":rows}


if __name__=="__main__":
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("--pin",default=PIN)
    cli.add_argument("--quick",action="store_true")
    a=cli.parse_args()
    variants=[(False,False,1),(True,False,1),(True,True,1)]
    if not a.quick:
        variants.extend([(True,True,2),(True,True,3)])
    print(json.dumps(profile(a.pin,variants),indent=2))
