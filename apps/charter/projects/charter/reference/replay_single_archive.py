"""Independently replay two immutable archived payments; not a Token policy validator."""
from hashlib import sha256
import json
import lzma
from pathlib import Path

from shared.benchmark_validation import CONTEXT_PIN, chain_metadata
from shared.chain_gang import validate_at_heights
from shared.transaction import Input, hash256
from spv_payment import RegtestHeaderChain
from spv_regtest import read_packet

ROOT = Path(__file__).resolve().parents[1] / 'fixtures/closed-single-v014-cofactor-regtest'
PINS = {'summary.json': '462734e7dd38c3a737a015b535f945e0f465c6fd4872937dade9af04f16390d8',
        'packets.json.xz': '12ddb7b0c1e443f90693c6ce2d3b40e92cfd22efbd824fcf09958e47b106009a',
        'recipient.json': '5a44687f788fc9c8dae28f8e1694c876642a59b5afb97dadb9ac0fc032c0b8f9'}


def main():
    for name, expected in PINS.items():
        if sha256((ROOT / name).read_bytes()).hexdigest() != expected:
            raise ValueError('archive hash mismatch: ' + name)
    engine = chain_metadata()
    if engine['commit'] != CONTEXT_PIN:
        raise ValueError('wrong chain-gang revision')
    report = json.loads((ROOT / 'summary.json').read_bytes())
    pins = json.loads((ROOT / 'recipient.json').read_bytes())
    with lzma.open(ROOT / 'packets.json.xz', 'rt') as stream:
        archive = json.load(stream)
    chain = RegtestHeaderChain(tuple(map(bytes.fromhex, archive['headers'])))
    if hash256(chain.headers[-1])[::-1].hex() != pins['tip']:
        raise ValueError('archive tip differs from pinned recipient')
    previous = None
    for row in report['payments']:
        entries = archive['payments'][str(row['generation'])]
        opened = [read_packet(chain, entry).open(chain)[0] for entry in entries]
        tx, *parents = opened
        if len(tx.inputs) != 3 or len(parents) != 3:
            raise ValueError('expected all three inputs and parents')
        for txin, parent, entry in zip(tx.inputs, parents, entries[1:], strict=True):
            if (entry['height'], entry['index']) >= (entries[0]['height'], entries[0]['index']):
                raise ValueError('parent does not precede payment')
            if txin.txid != parent.txid_wire() or txin.vout >= len(parent.outputs):
                raise ValueError('parent or selected output mismatch')
        if tx.txid() != row['txid'] or tx.inputs[2].outpoint().hex() != row['input_outpoint_wire']:
            raise ValueError('actual token input or txid mismatch')
        if previous is not None and tx.inputs[2].outpoint() != previous:
            raise ValueError('second payment does not spend first token output')
        validate_at_heights(tx, parents, spend_height=entries[0]['height'], activation_height=2,
                            utxo_heights=tuple(entry['height'] for entry in entries[1:]))
        total = sum(len(x.serialize()) for x in (parents[0], parents[1], tx))
        if total != row['bundle']['total']['bytes'] or total != 397971:
            raise ValueError('bundle size mismatch')
        previous = Input(tx.txid_wire(), pins['token_vout']).outpoint()
        print(json.dumps({'generation':row['generation'], 'txid':tx.txid(),
                          'token_prevout':tx.inputs[2].txid[::-1].hex()+':'+str(tx.inputs[2].vout),
                          'token_output':tx.txid()+':'+str(pins['token_vout']),
                          'bundle_bytes':total, 'chain_gang':'all inputs accepted'}))
    if len(report['payments']) != 2:
        raise ValueError('expected precisely two archive payments')
    print('Scope: archived locks/witnesses and inclusion only; no new node or Token policy validation')


if __name__ == '__main__':
    main()
