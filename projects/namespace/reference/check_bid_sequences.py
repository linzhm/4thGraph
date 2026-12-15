"""Separate opt-in three-final BID test. No previous nLockTime in v11 state."""
from check_header_block import policy,oracle,tx,replace,validate,lifecycle,mine,push

def test(strict):
    p=policy(oracle(bytes(80))['pk'],boundary=True,final_bid=strict)
    fund,opened,bid,_=lifecycle(p,mine(bytes(32),3)[1][0])
    print('strict',strict,'BID bytes',len(bid.serialize()))
    validate('equal zero',bid,(opened,fund))
    for index in range(3):
        inputs=list(bid.inputs)
        inputs[index]=replace(inputs[index],sequence=0xfffffffe)
        changed=replace(bid,inputs=tuple(inputs))
        for i in range(2):
            def image(t):
                return push(tx.preimage_forkid(t,i,opened.outputs[i].value,p.auction_code,0x41))
            old=image(bid)
            witness=bid.inputs[i].script
            assert witness.endswith(old)
            changed=changed.with_script(i,witness[:-len(old)]+image(changed))
        validate('non-final '+str(index),changed,(opened,fund),not strict)
if __name__=='__main__':
    test(False)
    test(True)
