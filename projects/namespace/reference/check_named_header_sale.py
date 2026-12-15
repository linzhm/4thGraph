"""One isolated regtest-shaped graph. Public fixture keys only. No RPC."""
from dataclasses import replace
from check_boundary import delivery, mine
from check_settle_header import (policy, oracle, tx, validate, free_output, prepare_open,
                                 prepare_bid, _encode_table, FEES)
from claim_lineage import rules
from namespace_project.path import PathState, compile_path
from namespace_project.single_claim import identity, edge
from namespace_project.direct_fixed_lease import lease_state
from namespace_project._fixture import _key
from namespace_project.buyout import prepare_listing, prepare_purchase
from offline_buyout import fixture_spend, fixture_witness
from offline_path_cli import checked_edge, funding
from offline_path_terminal import sponsor


def run(*, prefix_pair=False):
    p = policy(oracle(bytes(80))['pk'], boundary=True, inherit=True, prefix_pair=prefix_pair)
    if prefix_pair:
        from check_prefix_pair import checkpoint, exercise
        p, prefixes = p
    policies, legacy = rules(batch=True)
    path = compile_path(legacy.free_output, five=True,
                        named={'money':free_output(p),'moneygod':free_output(policies['moneygod'])})
    parent = tx.Transaction((tx.Input(b'R'*32,0),),(path.path(PathState()),))
    if prefix_pair:
        parent = checkpoint(parent, prefixes[b'mone.'])
    history = [parent]
    print('ROOT',parent.txid())
    def check(action, child, fund, slot=0):
        nonlocal parent
        assert child.inputs[0].outpoint()==tx.Input(parent.txid_wire(),slot).outpoint()
        validate(action,child,(parent,fund))
        print(action,child.txid(),len(child.serialize()))
        history.append(child)
        parent=child
    for depth,char in enumerate('money',1):
        selected=edge(path,{'money':p},'money'[:depth])
        slot=len(parent.outputs)-1
        check('EXPAND-'+char,checked_edge(selected,parent,slot,char),funding(parent,slot),slot)
    assert parent.outputs[0]==free_output(p)
    assert p.price_floor==1 and p.term_blocks==52500
    leader, winner, buyer = map(_key,(1,2,3))
    gate,t=132,130
    first,raised=(12800,25600) if prefix_pair else (6400,6800)
    fund=tx.Transaction((tx.Input(b'S'*32,0),),tuple(
        tx.Output(v,b'\x51') for v in [first+5000,raised+5000,5000,5000,10000,10000,10000,10000]))
    o=prepare_open(p,parent.serialize(),0,fund.serialize(),0,bidder=leader[2],zone=b'Z'*32,
                   opening_sats=first,gate_height=gate,**FEES)
    check('OPEN',o.transaction.with_script(0,o.covenant_script_sigs[0]),fund)
    opened=parent
    b=prepare_bid(p,parent.serialize(),fund.serialize(),1,_encode_table([(leader[2],first)]),
                  bidder=winner[2],zone=b'Y'*32,quote=raised,prefix_payees=p.prefix_payees,**FEES)
    bid=b.transaction
    for i,w in enumerate(b.covenant_script_sigs):
        bid=bid.with_script(i,w)
    check('BID',bid,fund)
    filler=[tx.Transaction((tx.Input(fund.txid_wire(),i),),(tx.Output(9000,b'\x51'),)) for i in range(4,8)]
    chain=[mine(bytes(32),t,[*filler,bid])]
    for h in range(t+1,t+4):
        chain.append(mine(tx.hash256(chain[-1][0]),h))
    lease=delivery(p,fund,chain,gate,t)
    assert lease.locktime==133 and lease.inputs[0].txid==bid.txid_wire()
    history.append(lease)
    parent=lease
    before=lease_state(p,lease.outputs[0])
    assert before.owner==winner[2] and before.credits==52500
    print('SETTLE',lease.txid(),len(lease.serialize()))
    raw,sale=prepare_listing(p,lease,12800,fund,2,5000)
    wrong=fixture_witness(p,lease,raw,buyer,sale.intent())
    validate('unauthorized LIST',raw.with_script(0,wrong),(lease,fund),False)
    listing=fixture_spend(p,lease,raw,winner,sale.intent())
    check('LIST',listing,fund)
    pay=sponsor(listing,12800)
    raw=prepare_purchase(p,lease,listing,buyer[2],pay,0,5000)
    # Re-sign each malformed template with the correct public fixture buyer.
    # A stale signature alone would not test the output covenant.
    for index in (1,6):
        changed=list(raw.outputs)
        other=6 if index==1 else 1
        changed[index]=replace(changed[index],value=changed[index].value-1)
        changed[other]=replace(changed[other],value=changed[other].value+1)
        bad=replace(raw,outputs=tuple(changed))
        witness=fixture_witness(p,listing,bad,buyer)
        validate('short payment '+str(index),bad.with_script(0,witness),(listing,pay),False)
    if prefix_pair:
        redirected=replace(raw.outputs[5],script=raw.outputs[1].script)
        bad=replace(raw,outputs=(*raw.outputs[:5],redirected,raw.outputs[6]))
        witness=fixture_witness(p,listing,bad,buyer)
        validate('redirect prefix to root',bad.with_script(0,witness),(listing,pay),False)
    successor=raw.outputs[0]
    lock=successor.script
    renewed=replace(successor,script=lock[:87]+(105000).to_bytes(4,'little')+lock[91:])
    bad=replace(raw,outputs=(renewed,*raw.outputs[1:]))
    witness=fixture_witness(p,listing,bad,buyer)
    validate('unpaid term reset',bad.with_script(0,witness),(listing,pay),False)
    purchase=fixture_spend(p,listing,raw,buyer)
    check('BUYOUT',purchase,pay)
    after=lease_state(p,purchase.outputs[0])
    assert after.owner==buyer[2] and after.zone==before.zone and after.credits==before.credits
    assert identity(lease.outputs[0])==identity(purchase.outputs[0])
    assert len(purchase.outputs)==7
    assert [x.value for x in purchase.outputs[1:]]==[200]*5+[11800]
    if prefix_pair:
        return exercise(p,prefixes,history,opened,bid,purchase)
    from namespace_project.direct_fixed_bid import payments
    assert [x.script for x in purchase.outputs[1:]]==[
        payments.p2pkh_lock(key) for key in (*p.prefix_payees[:5],winner[2])]
    print('CLAIM unavailable: five fixed P2PKH outputs, no prefix NFT share lock')
