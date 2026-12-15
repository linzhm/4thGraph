"""Fixed-size two-share experiment. No external proof, signer or network."""
from dataclasses import replace
from hashlib import sha256
from namespace_project import direct_fixed_source as src
from namespace_project.direct_fixed_bid import tx, script, payments
from namespace_project.direct_fixed_delivery import _lease_output
from namespace_project.direct_fixed_lease import lease_state
from namespace_project._fixture import _key, sign_digest
from namespace_project.buyout import prepare_listing, prepare_purchase
from offline_buyout import fixture_spend
from offline_path_terminal import sponsor
from check_settle_header import validate


def compile_pair(profile):
    """Called only inside the signed fixture's private Forth source copy."""
    root = src.SOURCE.parent
    def change(file, old, new):
        path = root / file
        text = path.read_text()
        assert text.count(old) == 1, old
        path.write_text(text.replace(old, new))

    # Slot 0 is the deployment root. Each other lock authenticates the exact
    # Lease code whose first push contains the same domain and terminal.
    base = src.compile_profile(profile, terminal=b'money.', batch=True)
    digest = sha256(b'isolated-prefix-pair/v1'+base.deploy_digest).digest()
    args = bytes.fromhex(profile['chain_id']), base.prefix_payees
    options = dict(price_floor=1, term_blocks=base.term_blocks, grace_blocks=base.grace_blocks,
                   bid_blocks=base.bid_blocks, deploy_digest=digest, variable_open=True,
                   transfer_occupancy=2000, batch=True)
    change('batch-eleven.fth','200 bsv-num op-8','400 bsv-num op-8')
    share = 'batch-share-eleven.fth'
    change(share,'100 bsv-num op-8','200 bsv-num op-8')
    change(share,'200 bsv-num op-8 op-num2bin op-swap','400 bsv-num op-8 op-num2bin op-swap')
    # An inherited PURCHASE has seven outputs, including its new Lease at 0.
    change(share,'exit-uint op-1 7 bsv-num','exit-uint op-1 8 bsv-num')
    prefixes, locks = {}, []
    for name in (b'm.', b'mo.', b'mon.', b'mone.'):
        beneficiary = src.compile_source(*args, terminal=name, **options)
        prefixes[name] = replace(beneficiary, inherit_buyout=True)
        compiled = src.compile_source(*args, terminal=b'money.', beneficiary=beneficiary.lease_code,
                                      share_target=name, **options)
        locks.append(compiled.locked_share)
    assert len(set(locks)) == 4
    # Reuse cumulative weighted-prefix-share arithmetic. Replace only the
    # serialized destination in each slot, checking value before concatenation.
    file = 'direct-fixed-experiment/weighted_auction.fth'
    source = (root/file).read_text()
    start = source.index(': weighted-next-prefix ')
    end = source.index(': weighted-prefix-outputs ')
    original = source[start:end]
    left = original.index('    op-dup op-0 op-numequal')
    right = original.index('op-4 op-roll op-swap op-cat')
    words = []
    for i, lock in enumerate(locks, 1):
        encoded = tx.Output(200, lock).serialize().hex()
        word = original[:left].replace(': weighted-next-prefix ', f': nft-slot-{i} ')
        word += f'    op-dup 200 bsv-num op-numequalverify bytes-hex {encoded} bsv-push '
        words.append(word + original[right:].replace('    op-endif',''))
    change(file, original, original + ''.join(words))
    change(file,' op-5 weighted-next-prefix','')
    for name in (file,'buyout-five-v5.fth'):
        for i in range(1,5):
            change(name, f'op-{i} weighted-next-prefix', f'op-{i} nft-slot-{i}')
    p = src.compile_source(*args, terminal=b'money.', **options)
    assert all(q.domain == p.domain for q in prefixes.values())
    return replace(p, prefix_locks=tuple(locks)), prefixes


def checkpoint(root, prefix):
    # Imported short-name Lease at slot 0. Slot 1 independently funds the Path.
    state = sha256(prefix.domain+b'mone.').digest()+_key(4)[2]+b'M'*32
    return replace(root, outputs=(_lease_output(prefix, state), *root.outputs))


def exercise(p, prefixes, history, opened, bid, purchase):
    anchor = history[0]
    q = prefixes[b'mone.']
    for parent, start in ((opened, 2), (bid, 3), (purchase, 1)):
        assert parent.outputs[start] == tx.Output(200, payments.p2pkh_lock(p.prefix_payees[0]))
        assert parent.outputs[start+1:start+5] == tuple(tx.Output(200, lock) for lock in p.prefix_locks)
    prior, holder = _key(4), _key(5)
    sponsor1 = sponsor(anchor, 0)
    raw, sale = prepare_listing(q, anchor, 12800, sponsor1, 0, 5000)
    listing = fixture_spend(q, anchor, raw, prior, sale.intent())
    validate('mone. LIST', listing, (anchor, sponsor1))
    sponsor2 = sponsor(listing, 12800)
    raw = prepare_purchase(q, anchor, listing, holder[2], sponsor2, 0, 5000)
    current = fixture_spend(q, listing, raw, holder)
    validate('mone. BUYOUT', current, (listing,sponsor2))
    assert lease_state(q,current.outputs[0]).owner == holder[2]
    print('mone.', current.txid(), len(current.serialize()))
    from check_batch_claim import build
    shares = ((opened,6), (purchase,5))
    root_id = 'ddfd99585ba391abdf9d4d1ccb83d54505d141ae091922ea3d5a961891472007'
    assert anchor.txid() == root_id and q.domain == p.domain
    assert q.lease_code.startswith(script.push(p.domain+b'mone.'))
    assert listing.inputs[0].outpoint() == tx.Input(anchor.txid_wire(),0).outpoint()
    assert current.inputs[0].outpoint() == tx.Input(listing.txid_wire(),0).outpoint()
    assert current.outputs[0].script[55:] == anchor.outputs[0].script[55:]
    claim = build(q,current,shares)
    funds = sponsor(current,0)
    parents = (current,opened,purchase,funds)

    def assemble(raw, key=holder, parent=current, selected=shares):
        tail = b''.join(i.outpoint() for i in raw.inputs[1:])
        image = tx.preimage_forkid(raw,0,parent.outputs[0].value,q.lease_code,65)
        payload = b'\x09'+bytes(56)+key[1]+sign_digest(key[0],tx.hash256(image))
        signed = raw.with_script(0,script.push(tail)+script.push(payload)+script.push(image))
        for i,(source,slot) in enumerate(selected,1):
            output = source.outputs[slot]
            assert raw.inputs[i].outpoint() == tx.Input(source.txid_wire(),slot).outpoint()
            image = tx.preimage_forkid(raw,i,output.value,output.script,65)
            signed = signed.with_script(i,script.push(tail)+script.push(parent.serialize())+script.push(image))
        return signed

    signed = assemble(claim)
    validate('mone. pair CLAIM',signed,parents)
    assert signed.outputs == (current.outputs[0],tx.Output(400,payments.p2pkh_lock(holder[2])))
    assert sum(t.outputs[i.vout].value for t,i in zip(parents,signed.inputs,strict=True)) == (
        sum(o.value for o in signed.outputs)+5000)
    print('CLAIM',signed.txid(),len(signed.serialize()),'shares',[(t.txid(),i) for t,i in shares])
    validate('old controller',assemble(claim,prior),parents,False)
    wrong = ((opened,5),shares[1])
    validate('mon. mixed with mone.',assemble(build(q,current,wrong),selected=wrong),parents,False)
    for label, outputs in (
        ('short payout',(claim.outputs[0],replace(claim.outputs[1],value=399))),
        ('old owner successor',(anchor.outputs[0],claim.outputs[1])),
        ('changed Zone',(replace(claim.outputs[0],script=current.outputs[0].script[:55]+b'X'*32+
                                 current.outputs[0].script[87:]),claim.outputs[1]))):
        validate(label,assemble(replace(claim,outputs=outputs)),parents,False)

    # Model only the UTXOs selected by this run, anchored at a known deployment.
    # Source acceptance comes from the checked spends above, never a pubkey list.
    # Follow only contract outputs from the pinned root. All sponsors are
    # external fixtures. Reject any missing, skipped or already spent edge.
    live = set()
    def record(t):
        live.update(tx.Input(t.txid_wire(),i).outpoint() for i in range(len(t.outputs)))

    record(anchor)
    for child in (*history[1:],listing,current):
        for item in child.inputs[:-1]:
            live.remove(item.outpoint())
        record(child)
    assert tx.Input(anchor.txid_wire(),0).outpoint() not in live
    record(funds)

    def consume(raw):
        points = {i.outpoint() for i in raw.inputs}
        if len(points) != 4 or not points <= live:
            return False
        live.difference_update(points)
        return True

    copied = replace(current,locktime=1)
    substituted = replace(claim, inputs=(tx.Input(copied.txid_wire(),0), *claim.inputs[1:]))
    fake = assemble(substituted,parent=copied)
    validate('same-lock copy: Script limitation',fake,(copied,opened,purchase,funds))
    assert not consume(fake)
    assert consume(signed) and not consume(signed)
    print('fixture view rejected copied endpoint and duplicate claim; production proof unavailable')
