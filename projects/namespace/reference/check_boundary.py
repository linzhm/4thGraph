"""Only local generated public test data, never query or sign on a service."""
from check_header_block import (tx,n,push,replace,prepare_settle,FEES,mine,branch,
    lifecycle,validate,oracle,policy)
from boundary_guard import MAX_LINKS

def delivery(p,fund,chain,gate,t):
    head,items=chain[0]
    boundary,last=chain[-1]
    bid=items[5]
    mid=b''.join(h for h,_ in chain[1:-1])
    leaves=[x.txid_wire() for x in items]
    cp,bp=[branch(leaves,i)[1] for i in (0,5)]
    wp=branch([x.txid_wire() for x in last],0)[1]
    sig=oracle(boundary)['regtest']
    lock=max(gate-1,t+3)
    prep=prepare_settle(p,bid.serialize(),fund.serialize(),3,**FEES)
    fields=[sig,boundary,wp,last[0].serialize(),cp,bp,5,mid,head,items[0].serialize()]
    def test(label,valid=False,changes=None,lt=lock,final=False):
        evidence=fields.copy()
        for i,value in (changes or {}).items():evidence[i]=value
        prefix=b''.join(n(x) if isinstance(x,int) else push(x) for x in evidence)
        spend=replace(prep.transaction,locktime=lt)
        if final:spend=replace(spend,inputs=tuple(replace(x,sequence=0xffffffff) for x in spend.inputs))
        for i in range(2):
            image=tx.preimage_forkid(spend,i,bid.outputs[i].value,p.auction_code,65)
            witness=(prefix if i==0 else b'')+push(spend.inputs[2].outpoint())+push(b'')+push(image)
            spend=spend.with_script(i,witness)
        validate(label,spend,(bid,fund),valid)
        return spend
    spend=test('boundary',True)
    print('T,D0,W',t,gate,lock,'lock',len(bid.outputs[0].script),'witness',
          [len(i.script) for i in spend.inputs],'bytes',len(spend.serialize()))
    if lock-t>10:
        test('early T+3 lock',lt=t+3)
        # A genuine earlier test signature must not authorize this later D0.
        early,block=chain[3]
        test('signed T+3 before D0',changes={
            0:oracle(early)['regtest'],1:early,2:b'',3:block[0].serialize(),7:mid[:160]})
        return spend
    test('early',lt=lock-1)
    test('future',lt=lock+1)
    test('final',final=True)
    test('missing head',changes={1:b''})
    test('bad signature',changes={0:sig[::-1]})
    test('wrong ancestor',changes={7:mid[::-1]})
    test('missing link',changes={7:mid[80:]})
    test('BID head',changes={8:head[::-1]})
    test('BID path',changes={5:bp[::-1]})
    test('wrong T',changes={9:last[0].serialize()})
    test('wrong W',changes={3:items[0].serialize()})
    test('wrong W root',changes={2:bytes(32)})
    return spend

def offline():
    p=policy(oracle(bytes(80))['pk'],boundary=True)
    for gate in (132,194):
        fund,opened,bid,filler=lifecycle(p,mine(bytes(32),3)[1][0],gate)
        validate('OPEN',opened,(fund,))
        validate('BID',bid,(opened,fund))
        chain=[mine(bytes(32),130,[*filler,bid])]
        for h in range(131,max(gate,134)):
            chain.append(mine(tx.hash256(chain[-1][0]),h))
        delivery(p,fund,chain,gate,130)
        if gate==132:
            # Independent Script-only vector for a nonempty boundary path.
            other=tx.Transaction((tx.Input(b'X'*32,0),),(tx.Output(1,b'\x51'),))
            chain[-1]=mine(tx.hash256(chain[-2][0]),133,[other])
            delivery(p,fund,chain,gate,130)
if __name__=='__main__':offline()
