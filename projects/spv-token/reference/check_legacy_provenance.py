"""Synthetic lineage-role probe against the old public validator.

The loader simulates already-confirmed transactions; no signature, inclusion or
consensus claim follows. This does not exercise the new Forth validator.
"""
from types import SimpleNamespace
from confirmed_lineage import ConfirmedLineage
from mint import MintPolicy, prepare_mint
from mint_events import Deposit, DepositPosition, EMPTY_ROOT, MintEvents
from operational_token import TokenPolicy
from shared.transaction import Input, Output, Transaction, preimage_forkid
from statement import AssetDescriptor

key=bytes.fromhex('0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798')
fee=bytes.fromhex('76a914'+'11'*20+'88ac')
funding=Transaction((Input(bytes(32),0),),(Output(10000,b'\x51'),))
anchor=Input(funding.txid_wire(),0)
asset=AssetDescriptor(1,anchor.outpoint(),6,7,bytes(12)+b'a'*20,b'p'*32)
token=TokenPolicy((b'\x51',),key)
mint=MintPolicy(asset,84532,b'r'*20,key,token.lock)
genesis=Transaction((anchor,),(Output(1500,mint.state_lock(EMPTY_ROOT)),Output(8000,fee)))
deposit=Deposit(DepositPosition(84532,7,b'r'*20,b'd'*32,1),asset.reserve_asset,1,asset.asset_id(),100,0,key)
sponsor=Transaction((Input(b's'*32,0),),(Output(2000,fee),))
valid=prepare_mint(mint,genesis,MintEvents(),deposit,Input(sponsor.txid_wire(),0)).transaction
shaped=valid.outputs[1]
invalid=Transaction((Input(genesis.txid_wire(),1),),(shaped,))
assert valid.inputs[0].txid == invalid.inputs[0].txid == genesis.txid_wire()
assert valid.inputs[0].vout == 0 and invalid.inputs[0].vout == 1
rows=(funding,genesis,sponsor,valid,invalid)
loaded={r.txid_wire():r.serialize() for r in rows}
profile=SimpleNamespace(freeze_key=key,guards=1,lock=lambda _asset,_key:b'\x51')
lineage=ConfirmedLineage(mint,token,((profile,None),),loaded.get)
assert lineage.token(valid.txid_wire(),1)==token.parse(shaped.script)
assert token.parse(invalid.outputs[0].script)==token.parse(shaped.script)
changed=Transaction(invalid.inputs,(Output(999,b'\x51'),))
none=preimage_forkid(invalid,0,genesis.outputs[1].value,fee,0x42)
assert none == preimage_forkid(changed,0,genesis.outputs[1].value,fee,0x42)
assert none[-40:-8] == bytes(32)
assert preimage_forkid(invalid,0,genesis.outputs[1].value,fee,0x41) != preimage_forkid(changed,0,genesis.outputs[1].value,fee,0x41)
try:
    lineage.token(invalid.txid_wire(),0)
except ValueError as error:
    print('negative rejection:',str(error))
    assert str(error)=='token output is not linked to an authorized administrative input'
else: raise AssertionError('ordinary parent unexpectedly authenticated token creation')
print('control: valid issuance vout accepted; same-genesis ordinary child rejected; no signature or consensus validated')
from prepared_lifecycle import Policy as LifecyclePolicy, Previous
other=bytes.fromhex('02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5')
policy=LifecyclePolicy(asset,None,key,other)  # VK is unused for this state-classification-only probe.
fee_state=policy.state(Previous(genesis,1))
print('legacy lifecycle ordinary fee state:',fee_state)
assert fee_state.units == 0
