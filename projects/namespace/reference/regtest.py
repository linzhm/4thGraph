"""Fresh isolated node: current 4thGraph Root -> OPEN -> BID -> SETTLE -> Lease lifecycle."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json, sys
from pathlib import Path
from tempfile import TemporaryDirectory

repo=Path(__file__).resolve().parents[3]
reference=repo/'projects/namespace/reference'
sys.path[:0]=[str(repo/'src'),str(reference/'fourthgraph/paired_auction'),str(reference/'fourthgraph'),str(reference)]
from fourthgraph.bsv import transaction as tx
from fourthgraph.bsv.script import push
from fourthgraph.workflow.project_contract import ProjectContract
from root import compile_root
from replay import _key
from lease.contract import LeaseState, compile_lease
from replay_lease import sign
import verify_node
verify_node.NODE_ARGS += ('-txindex=1',)

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--pair-manifest',type=Path,required=True)
parser.add_argument('--pair-sha256',required=True)
parser.add_argument('--lease-manifest',type=Path,required=True)
parser.add_argument('--lease-sha256',required=True)
args=parser.parse_args()
pair_digest=args.pair_sha256
lease_digest=args.lease_sha256
pc=ProjectContract(args.pair_manifest,pair_digest)
lc=ProjectContract(args.lease_manifest,lease_digest)
miner=_key(1); payout=_key(17)[2]; bidders=tuple(_key(i) for i in (19,20,21)); buyer=_key(22); sponsor=_key(23)
prices=(100001,110002,121003)

def require(ok,msg):
    if not ok: raise ValueError(msg)

def addr(keyhash):
    payload=b'\x6f'+keyhash
    n=int.from_bytes(payload+tx.hash256(payload)[:4],'big'); alphabet='123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'; res=''
    while n: n,d=divmod(n,58); res=alphabet[d]+res
    return res

def wallet_unlock(unsigned,index,prev,key,pub=False):
    out=prev.outputs[unsigned.inputs[index].vout]
    digest=tx.hash256(tx.preimage_forkid(unsigned,index,out.value,out.script,0x41))
    return push(sign(key[0],digest))+(push(key[1]) if pub else b'')

def check_lock(contract,output):
    params={s['name']:output.script[s['offset']:s['offset']+s['length']].hex() for s in contract.package['parameters']}
    return contract.build_script_pubkey(contract.package['profile']+'@'+contract.package['template_version'],params)==output.script

def pair_assemble(parent,unsigned,path,fund=None,key=None):
    result=unsigned
    for i in (0,1):
        require(pc.recognize(parent,i)['status']=='Match','paired parent mismatch')
        require(check_lock(pc,parent.outputs[i]),'paired lock mismatch')
        pc.prepare(parent,unsigned,i,path)
        result=result.with_script(i,pc.build_script_sig(parent,unsigned,i,path))
    if fund: result=result.with_script(2,wallet_unlock(unsigned,2,fund,key))
    return result

def lease_assemble(prev,unsigned,action,owner,fund):
    require(lc.recognize(prev,0)['status']=='Match' and check_lock(lc,prev.outputs[0]),'lease parent mismatch')
    prepared=lc.prepare(prev,unsigned,0,action,owner[1])
    auth=sign(owner[0],bytes.fromhex(prepared['digest']))
    witness=lc.build_script_sig(prev,unsigned,0,action,owner[1],authorizations=(auth,))
    return unsigned.with_script(0,witness).with_script(1,wallet_unlock(unsigned,1,fund,sponsor))

def run(data_dir):
    (data_dir/'bitcoin.conf').write_text('checknonfinalfreq=200\n')
    lease=compile_lease(renewal_recipient=payout)
    with verify_node.node(data_dir) as (rpc,version):
        require(rpc('getblockcount')=='0','expected fresh chain')
        chain=rpc('getblockhash',0)
        program=compile_root(chain_id=bytes.fromhex(chain),payout_hash=payout,lease_code=lease.code,credential_amount=22000)
        pair=program.pair
        address=addr(miner[2])
        def mine(count=1):
            hashes=json.loads(rpc('generatetoaddress',count,address)); require(len(hashes)==count,'block count'); return hashes[-1]
        mine(101)
        accepted={}; rejects={}
        def send(t):
            value=rpc('sendrawtransaction',t.serialize().hex()); require(value==t.txid(),'node txid mismatch')
        def publish(label,t):
            send(t); b=mine(); info=json.loads(rpc('getblock',b,1)); require(t.txid() in info['tx'],'tx absent from block')
            require(rpc('getrawtransaction',t.txid(),'false')==t.serialize().hex(),'node bytes mismatch')
            accepted[label]={'txid':t.txid(),'block_hash':b,'height':info['height'],'bytes':len(t.serialize()),'witness_bytes':[len(x.script) for x in t.inputs],'transaction_hex':t.serialize().hex()}
        def reject(label,t):
            import subprocess
            try: send(t)
            except subprocess.CalledProcessError as e:
                reason=e.stderr.strip(); require('error code: -26' in reason and 'mandatory-script-verify-flag-failed' in reason,'not a script failure: '+reason); rejects[label]=reason
            else: raise ValueError('node accepted '+label)
        base=json.loads(rpc('getblock',rpc('getblockhash',1),1)); coinbase=tx.Transaction.parse(bytes.fromhex(rpc('getrawtransaction',base['tx'][0],'false')))
        outs=[tx.Output(program.root_amount,program.root_lock)]
        outs.extend(tx.Output(value+10000,pair.payments.p2pk_lock(key[1])) for value,key in zip(prices,bidders,strict=True))
        outs.extend(tx.Output(20000,pair.payments.p2pk_lock(sponsor[1])) for _ in range(4))
        outs.append(tx.Output(coinbase.outputs[0].value-sum(o.value for o in outs)-10000,pair.payments.p2pkh_lock(miner[2])))
        unsigned=tx.Transaction((tx.Input(coinbase.txid_wire(),0),),tuple(outs))
        root=unsigned.with_script(0,wallet_unlock(unsigned,0,coinbase,miner,pub=True)); publish('root',root)
        free=program.allocation_witness(program.allocate(root),root); publish('allocation',free)
        cursor=program.first_state(free,bidders[0][2],sha256(b'rooted opening zone').digest(),prices[0])
        opening=program.opening(free,root,cursor,funding_vout=1)
        previous=program.opening_witness(opening,free,root,bidders[0][0],cursor); publish('open',previous)
        for index,label in enumerate(('bid_one','bid_two'),start=1):
            state=replace(cursor,leader=bidders[index][2],zone=sha256(label.encode()).digest(),price=prices[index])
            unsigned=pair.bid(previous,root,cursor,state,funding_vout=index+1)
            bid=pair_assemble(previous,unsigned,'bid',root,bidders[index])
            if index==1:
                altered=replace(bid,outputs=bid.outputs[:-1]+(replace(bid.outputs[-1],value=bid.outputs[-1].value-1),))
                reject('mutated_bid_output',altered)
                reject('missing_funding_signature',bid.with_script(2,b''))
                sig=bytearray(bid.inputs[2].script); sig[12]^=1
                reject('mutated_funding_signature',bid.with_script(2,bytes(sig)))
            publish(label,bid)
            require(bid.outputs[2]==tx.Output(cursor.price,pair.payments.p2pkh_lock(cursor.leader)),'wrong refund')
            previous,cursor=bid,state
        settled=pair_assemble(previous,pair.settlement(previous,cursor),'settle')
        mine(pair.close_height+1-int(rpc('getblockcount')))
        wrong=replace(settled,outputs=(replace(settled.outputs[0],script=settled.outputs[0].script+b'\x61'),)+settled.outputs[1:])
        reject('mutated_settle_output',wrong); publish('settle',settled)
        for vout in (0,1): require(rpc('gettxout',previous.txid(),vout,'false') in ('','null'),'pair input still unspent')
        require(rpc('gettxout',settled.txid(),0,'false') not in ('','null'),'lease output missing')
        issued=LeaseState(cursor.round_id,cursor.leader,cursor.zone,pair.expiry_height)
        updated=replace(issued,zone=sha256(b'rooted changed Zone').digest())
        transferred=replace(updated,owner=buyer[2]); renewed=replace(transferred,expiry=transferred.expiry+lease.renewal_period)
        change=(9000,sponsor[2]); previous=settled; old=issued
        for i,(action,state,owner) in enumerate((('update',updated,bidders[2]),('transfer',transferred,bidders[2]),('renew',renewed,buyer)),start=4):
            unsigned=lease.candidate(action,previous,root,i,state,change=change)
            signed=lease_assemble(previous,unsigned,action,owner,root)
            if action=='renew':
                prepared=lc.prepare(previous,unsigned,0,action,owner[1])
                wrong_auth=sign(bidders[2][0],bytes.fromhex(prepared['digest']))
                wrong_witness=lc.build_script_sig(previous,unsigned,0,action,owner[1],authorizations=(wrong_auth,))
                reject('previous_owner_signature',signed.with_script(0,wrong_witness))
                wrong=replace(signed,outputs=(signed.outputs[0],replace(signed.outputs[1],value=signed.outputs[1].value-1),signed.outputs[2]))
                reject('mutated_renew_payment',wrong)
            publish(action,signed)
            lease.check_transition(action,old,state,height=accepted[action]['height'])
            require(lease.state(signed.outputs[0])==state,'incorrect confirmed lease state')
            previous,old=signed,state
        require(rpc('gettxout',previous.txid(),0,'false') not in ('','null'),'renewed lease absent')
        # The Script does not enforce expiry. Confirm an otherwise valid renewal
        # at expiry and check that the application rejects its confirmed height.
        late_state=replace(renewed,expiry=renewed.expiry+lease.renewal_period)
        late_unsigned=lease.candidate('renew',previous,root,7,late_state,change=change)
        late=lease_assemble(previous,late_unsigned,'renew',buyer,root)
        mine(renewed.expiry-1-int(rpc('getblockcount')))
        publish('late_renew_native',late)
        require(accepted['late_renew_native']['height']==renewed.expiry,'late control height mismatch')
        try:
            lease.check_transition('renew',renewed,late_state,height=accepted['late_renew_native']['height'])
        except ValueError:
            pass
        else:
            raise ValueError('application unexpectedly accepted late renewal')
        require(rpc('gettxout',previous.txid(),0,'false') in ('','null'),'late renewal did not consume lease')
        require(rpc('gettxout',late.txid(),0,'false') not in ('','null'),'late successor absent')
        return {'status':'pass','scope':'fresh node fixed fixture, current 4thGraph compiler and host, WASM paired and Lease witnesses; Root and OPEN reference construction; public test wallet','node':version,'image':verify_node.IMAGE,'network':'none','genesis':chain,'pair_manifest_sha256':pair_digest,'lease_manifest_sha256':lease_digest,'accepted':accepted,'rejected':rejects,'lease_outpoint':late.txid()+':0','late_renew_application_eligible':False,'expiry_enforcement':'reference application checks confirmation height; fixture Script does not enforce it'}

with TemporaryDirectory(prefix='namespace-oneabi-live-') as data:
    report=run(Path(data).resolve())
print(json.dumps(report,indent=2))
