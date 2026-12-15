"""Only isolated BSV regtest. No wallet, external peers or mempool submission."""
from check_settle_header import (tx,n,push,pack,oracle,policy,prepare_open,prepare_bid,
    prepare_settle,free_output,FEES,_encode_table,validate,replace)
from block_paths import branch
import json,sys,tempfile,subprocess
from pathlib import Path
from verify_node import node
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'resolver/research'))
from live_direct_reorg_fixture import _stdin_rpc

def mine(prev,height,extra=()):
    cb=tx.Transaction((tx.Input(bytes(32),0xffffffff,n(height)+b'\0'),),
                      (tx.Output(10000000,b'\x51'),),version=1)
    items=[cb,*extra]
    root=branch([x.txid_wire() for x in items],0)[0]
    prefix=pack('<I',0x20000000)+prev+root+pack('<II',1700000000+height,0x207fffff)
    for nonce in range(10000):
        head=prefix+pack('<I',nonce)
        if int.from_bytes(tx.hash256(head),'little') <= 0x7fffff << 232:
            return head,items
    raise AssertionError('nonce')

def raw(head,items):
    return (head+tx.compact(len(items))+b''.join(x.serialize() for x in items)).hex()

def lifecycle(p,coin,gate=132):
    # Seed exactly one fixture Free from a mature regtest coinbase.
    fund=tx.Transaction((tx.Input(coin.txid_wire(),0),),
        (free_output(p),*(tx.Output(x,b'\x51') for x in [11400,11800,5000,10000,10000,10000,10000])))
    leader=b'L'*20
    o=prepare_open(p,fund.serialize(),0,fund.serialize(),1,bidder=leader,
                   zone=b'Z'*32,opening_sats=6400,gate_height=gate,**FEES)
    opened=o.transaction.with_script(0,o.covenant_script_sigs[0])
    b=prepare_bid(p,opened.serialize(),fund.serialize(),2,_encode_table([(leader,6400)]),
        bidder=b'B'*20,zone=b'Y'*32,quote=6800,prefix_payees=p.prefix_payees,**FEES)
    bid=b.transaction
    for i,w in enumerate(b.covenant_script_sigs):bid=bid.with_script(i,w)
    filler=[tx.Transaction((tx.Input(fund.txid_wire(),i),),(tx.Output(9000,b'\x51'),)) for i in range(4,8)]
    return fund,opened,bid,filler

def delivery(p,fund,head,items,index,height):
    bid=items[index]
    leaves=[x.txid_wire() for x in items]
    cp,bp=[branch(leaves,i)[1] for i in (0,index)]
    sig=oracle(head)['regtest']
    prep=prepare_settle(p,bid.serialize(),fund.serialize(),3,**FEES)
    def test(label,valid=False,c=cp,b=bp,pos=index,lock=height+3,cb=items[0].serialize(),h=head):
        spend=replace(prep.transaction,locktime=lock)
        for i in range(2):
            image=tx.preimage_forkid(spend,i,bid.outputs[i].value,p.auction_code,65)
            prefix=push(c)+push(b)+n(pos)+push(sig)+push(h)+push(cb) if not i else b''
            spend=spend.with_script(i,prefix+push(spend.inputs[2].outpoint())+push(b'')+push(image))
        validate(label,spend,(bid,fund),valid)
        return spend
    spend=test('depth '+str(len(cp)//32),True)
    print('lock',len(bid.outputs[0].script),'witness',[len(x.script) for x in spend.inputs],'tx',len(spend.serialize()))
    if index>1:
        test('early',lock=height+2)
        test('coinbase path',c=cp[::-1])
        test('bid path',b=bp[::-1])
        test('index',pos=index-1)
        test('high index',pos=index+(1<<(len(cp)//32)))
        test('short',b=bp[:-32])
        test('partial',b=bp[:-1],c=cp[:-1])
        test('excess',b=bytes(1056),c=bytes(1056))
        test('coinbase',cb=items[0].serialize()[:-1]+b'X')
        test('header',h=head[:-1]+b'X')
    return spend

def main():
    p=policy(oracle(bytes(80))['pk'],paths=True)
    genesis=bytes(32)
    coin=mine(genesis,3)[1][0]
    fund,opened,bid,filler=lifecycle(p,coin)
    for extras in ([bid],[*filler,bid]):
        head,items=mine(genesis,130,extras)
        delivery(p,fund,head,items,len(extras),130)

def live(boundary_gate=None):
    p=policy(oracle(bytes(80))['pk'],paths=True,boundary=boundary_gate is not None)
    with tempfile.TemporaryDirectory() as tmp,node(Path(tmp)) as (rpc,version):
        print(version)
        prev=bytes.fromhex(rpc('getbestblockhash'))[::-1]
        with Path(tmp,'prefix').open('w') as out:
            for height in range(1,128):
                head,items=mine(prev,height)
                if height==3:coin=items[0]
                print(raw(head,items),file=out)
                prev=tx.hash256(head)
        result=subprocess.run(['container','exec',rpc.container_id,'sh','-ec',
            'while read -r line; do echo "$line" | bitcoin-cli -regtest -datadir=/data -stdin submitblock; done </data/prefix'],
            capture_output=True,text=True,timeout=150)
        print('bootstrap',result.returncode,result.stdout[:100],result.stderr[:140],rpc('getblockcount'))
        assert rpc('getbestblockhash')==prev[::-1].hex()
        def submit(height,extra=(),early=False):
            nonlocal prev
            head,items=mine(prev,height,extra)
            status=_stdin_rpc(rpc,'submitblock',raw(head,items))
            print(height,status,tx.hash256(head)[::-1].hex())
            if early:
                assert 'nonfinal' in status and rpc('getbestblockhash')==prev[::-1].hex()
            else:
                assert status in ('','null')
                prev=tx.hash256(head)
                assert rpc('getbestblockhash')==prev[::-1].hex()
            return head,items
        fund,opened,bid,filler=lifecycle(p,coin,132 if boundary_gate is None else boundary_gate)
        submit(128,[fund])
        submit(129,[opened])
        head,items=submit(130,[*filler,bid])
        if boundary_gate is not None:
            from check_boundary import delivery as anchored
            chain=[(head,items)]
            end=max(133,boundary_gate-1)
            for j in range(131,end+1):
                chain.append(submit(j))
            assert rpc("getbestblockhash")==tx.hash256(chain[-1][0])[::-1].hex()
            spend=anchored(p,fund,chain,boundary_gate,130)
            submit(end+1,[spend])
            assert json.loads(rpc("gettxout",spend.txid(),0))["confirmations"]==1
            print("confirmed",end+1,spend.txid())
            return
        submit(131)
        submit(132)
        spend=delivery(p,fund,head,items,5,130)
        submit(133,[spend],early=True)
        submit(133)
        submit(134,[spend])
        assert json.loads(rpc('gettxout',spend.txid(),0))['confirmations']==1
        print('minted',spend.txid())

if __name__=='__main__':
    live() if sys.argv[1:]==['--node'] else main()
