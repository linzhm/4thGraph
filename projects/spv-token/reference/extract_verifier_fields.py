"""Extract archived verifier witness fields and public inputs for Forth.

Reads existing fixed regtest data; does not construct Script or create proof.
"""
import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path

from fourthgraph.bsv.transaction import Transaction, preimage_all
from extract_holder_fields import pushes

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / 'projects/spv-token/workspace/fixture-7112c52'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with lzma.open(DATA / 'packets.json.xz', 'rt') as stream:
        archive = json.load(stream)
    summary = json.loads((DATA / 'summary.json').read_text())
    pins = json.loads((DATA / 'recipient.json').read_text())
    for generation in ('1', '2'):
        packets = archive['payments'][generation]
        tx, companion, verifier, parent = [Transaction.parse(bytes.fromhex(x['raw'])) for x in packets]
        fields = pushes(tx.inputs[1].script)
        if tuple(map(len, fields)) != (1248, 1454, 73, 41, 8, 32, 108, 192):
            raise ValueError('unexpected verifier field lengths')
        packet, previous_companion, metadata, state, quantity, policy, prevouts, preimage = fields
        previous_packets = archive['payments'].get('1')
        expected_previous = bytes(1454) if generation == '1' else bytes.fromhex(previous_packets[1]['raw'])
        if previous_companion != expected_previous:
            raise ValueError('wrong previous companion witness')
        if any(txin.txid != source.txid_wire() for txin, source in zip(tx.inputs, (companion, verifier, parent), strict=True)):
            raise ValueError('parent txid mismatch')
        if prevouts != b''.join(txin.outpoint() for txin in tx.inputs):
            raise ValueError('ordered prevouts differ from the payment')
        if policy.hex() != pins['policy']:
            raise ValueError('policy differs from recipient pins')
        previous = verifier.outputs[tx.inputs[1].vout]
        if preimage != preimage_all(tx, 1, previous.value, previous.script[-35:]):
            raise ValueError('verifier preimage differs from actual transaction and prevout')
        record = summary['payments'][int(generation) - 1]
        statement = bytes.fromhex(record['public_statement'])
        artifact = json.loads((DATA / f'{generation}-proof.json').read_text())
        public = b''.join(int(v).to_bytes(16, 'big') for v in artifact['public_signals'])
        if len(statement) != 212 or len(public) != 32 or sha256(sha256(statement).digest()).digest() != public:
            raise ValueError('archived public statement and signals disagree')
        output = args.output / generation
        output.mkdir(parents=True, exist_ok=False)
        values = (('proof-core', packet[:960]), ('cofactor-preimages', packet[960:1152]),
                  ('public-msm-point', packet[1152:]), ('previous-companion', previous_companion),
                  ('parent-metadata', metadata), ('output-state', state), ('parent-quantity', quantity),
                  ('policy-digest', policy), ('ordered-prevouts', prevouts), ('verifier-preimage', preimage),
                  ('public-statement', statement), ('public-inputs', public))
        for name, value in values:
            (output / f'{name}.bin').write_bytes(value)
        print(f'generation {generation}: extracted proof, public inputs and seven context fields')


if __name__ == '__main__':
    main()
