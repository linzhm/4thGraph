"""Offline comparison only. Never submit Relay spends or bypass the signed guard."""
from check_header_block import mine, tx, branch, validate
import check_named_header_sale as sale
from fork_relay import Candidate, locator, state_output, spend
from cw144 import window_bytes
from model import u32
from relay import carrier_output
from model import row_for
from test_carrier_reorg import RecoveredRelay

H = tx.hash256
ROOT_ID = '1b03dd4221c048b82843fa8761372189aafdf872fc255b237db7ad99ba09ab37'
BID_ID = '7501e78565bd48e6e275f2f2a04ee79439c0ac4fe2b668510ecf54c2abcd8517'


def signed_control():
    # Observe the actual checked transaction, keeping the entire existing test intact.
    original = sale.delivery
    captured = []

    def observe(policy, fund, blocks, gate, height):
        spend = original(policy, fund, blocks, gate, height)
        bid = blocks[0][1][5]
        assert bid.txid() == BID_ID and gate == 132 and height == 130
        assert all(spend.inputs[i].outpoint() == tx.Input(H(bid.serialize()), i).outpoint()
                   for i in (0, 1))
        captured.append(bid.serialize())
        return spend

    sale.delivery = observe
    try:
        sale.run()
    finally:
        sale.delivery = original
    return tx.Transaction.parse(captured[0])


def checkpoint():
    rows = []
    prev = bytes(32)
    for height in range(3, 150):
        header, _ = mine(prev, height)
        rows.append(row_for(header, rows[-1].work if rows else 0))
        prev = H(header)
    first = Candidate(149, tuple(rows))
    root = tx.Transaction((tx.Input(bytes(32), 0xffffffff, b'\x01\x03'),), (
        state_output(first, b'', first, 100000), carrier_output(header, 149, bytes(32), 0)))
    return first, root


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def block_root(block):
    header, items = block
    require(branch([item.txid_wire() for item in items], 0)[0] == header[36:68], 'merkle')
    return H(header)


def compare():
    bid = signed_control()
    initial, root = checkpoint()
    require(root.txid() == ROOT_ID, 'different deployment')
    print('relay root', root.txid())
    base = {root.txid(): root.serialize()}
    build = RecoveredRelay(initial, (root.txid(),), base)
    archive = dict(base)

    def extend(parent, block):
        previous = build.latest
        child = build.prepare(block[0], locator(parent))
        validate('relay-step', child, (previous,))
        archive[child.txid()] = child.serialize()
        return child

    chain, carriers = [], []
    prev = initial.tip.hash
    parent = root
    for height in range(150, 154):
        block = mine(prev, height, [bid] if height == 150 else ())
        prev = block_root(block)
        chain.append(block)
        parent = extend(parent, block)
        carriers.append(parent)
    boundary = prev
    # A second valid source branch lacks this BID. No external state is spent.
    fork = []
    prev, parent = initial.tip.hash, root
    for height in range(150, 155):
        block = mine(prev, height)
        prev = block_root(block)
        previous, index = build.latest, build.index
        parent = extend(parent, block)
        if height == 150:
            assert build.pending.tip.work < build.selected.tip.work
            false_best = state_output(build.pending, build.index, build.pending,
                                      parent.outputs[0].value)
            forged = spend(previous, u32(0)+index, window_bytes(initial.window),
                           block[0], (false_best, parent.outputs[1]))
            validate('force lower-work selection', forged, (previous,), False)
        fork.append(parent)

    def evaluate(active_tip, carrying, claimed, source):
        # active_tip comes independently from the local test scenario, never the witness.
        require(block_root(carrying) == active_tip, 'inactive carrier')
        require(carrying[0][4:36] == boundary, 'carrier parent')
        row_for(carrying[0], 0)
        ids = (root.txid(), *(item.txid() for item in carrying[1][1:]))
        require(claimed.txid() == ids[-1], 'stale state')
        current = RecoveredRelay(initial, ids, archive)
        require(current.latest == claimed, 'state bytes')
        require(len(source) == 4, 'window')
        require(len(source[0][1]) == 2 and source[0][1][1].txid() == BID_ID, 'wrong BID')
        head = initial.tip.hash
        for h, block in enumerate(source, 150):
            require(block[0][4:36] == head, 'broken ancestry')
            require(block[1][0] == mine(head, h)[1][0], 'fixture coinbase')
            head = block_root(block)
        require(current.selected.height == 153 and current.selected.tip.hash == head,
                'not selected')
        return current.selected.tip.work

    # Same-height carrier replacements. These are raw synthetic block fixtures,
    # not claims of consensus validity or an independently proven best chain.
    def carrying(rows):
        return mine(boundary, 154, rows)

    normal = carrying(carriers)
    weak = carrying(carriers + fork[:1])
    tied = carrying(carriers + fork[:4])
    strong = carrying(carriers + fork)
    rollback = carrying(carriers[:-1])
    # Separate test inputs pin the carrier tip, outside the supplied packets.
    # They model five snapshots and do not prove that any is the live best tip.
    pins = {name: bytes.fromhex(value)[::-1] for name, value in {
        'normal': '15a4f7ac97a76fc2289ce0910daa7097500cba7ce7a619c1e08cd445dce18155',
        'weak': '607bb96932a495be0fdab733cfc8b11c8eedd25304d498113d42d9a0cffcca6b',
        'tied': '2a7696485f177aede6c6c0b843f20c43ed0f804716db6b2903fbf5419d87ab68',
        'strong': '758f6dff976901b965dfb1ad4bf69c1e2e324d59a47fde9c358287aa69d3c426',
        'rollback': '5a7a61856f433dde032e9edac43bcf370a421a8c7ec481b51dd54bd1a6b60a37'
    }.items()}
    work = evaluate(pins['normal'], normal, carriers[-1], chain)
    for name, block in (('weak', weak), ('tied', tied)):
        assert evaluate(pins[name], block, block[1][-1], chain) == work

    def reject(reason, active, packet, latest, source=chain):
        try:
            evaluate(pins[active], packet, latest, source)
        except ValueError as error:
            assert str(error) == reason, error
            print('rejected', reason)
        else:
            raise AssertionError(reason)

    reject('stale state', 'weak', weak, carriers[-1])
    reject('inactive carrier', 'rollback', normal, carriers[-1])
    reject('not selected', 'rollback', rollback, carriers[-2])
    reject('not selected', 'strong', strong, fork[-1])
    reject('broken ancestry', 'normal', normal, carriers[-1], chain[:1]+chain[2:3]+chain[1:2]+chain[3:])
    reject('wrong BID', 'normal', normal, carriers[-1],
           [mine(initial.tip.hash, 150, [root])] + chain[1:])
    reject('merkle', 'normal', normal, carriers[-1],
           chain[:3] + [(chain[3][0], [chain[3][1][0], root])])
    print('host only: work', work, 'carrier bytes', sum(len(c.serialize()) for c in carriers))
    print('T=150 W=153 signed lower bound=154 carrier=154 after confirmation>=155')


if __name__ == '__main__':
    compare()
