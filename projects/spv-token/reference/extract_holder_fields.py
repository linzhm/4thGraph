"""Extract structured fixed holder-witness fields from the archived payments.

This read-only archive tool never constructs a Script or signs a transaction.
"""
import argparse
import json
import lzma
from pathlib import Path

from fourthgraph.bsv.transaction import Transaction, preimage_all

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / 'projects/spv-token/workspace/fixture-7112c52'


def pushes(script):
    cursor, fields = 0, []
    while cursor < len(script):
        opcode = script[cursor]
        cursor += 1
        if opcode <= 75:
            size = opcode
        elif opcode in (76, 77, 78):
            width = {76: 1, 77: 2, 78: 4}[opcode]
            if cursor + width > len(script):
                raise ValueError('truncated push length')
            size = int.from_bytes(script[cursor:cursor + width], 'little')
            cursor += width
        else:
            raise ValueError('holder witness is not push-only')
        if cursor + size > len(script):
            raise ValueError('truncated pushed field')
        fields.append(script[cursor:cursor + size])
        cursor += size
    return fields


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with lzma.open(DATA / 'packets.json.xz', 'rt') as stream:
        archive = json.load(stream)
    for generation in ('1', '2'):
        packets = archive['payments'][generation]
        tx, companion, verifier, parent = [Transaction.parse(bytes.fromhex(x['raw'])) for x in packets]
        signature, funding, prevouts, preimage = pushes(tx.inputs[2].script)
        if tuple(map(len, (signature, funding, prevouts, preimage))) != (71, 1454, 108, 944):
            raise ValueError('unexpected holder field lengths')
        if signature[-1] != 0x41 or funding != companion.serialize():
            raise ValueError('unexpected signature type or companion bytes')
        if any(txin.txid != source.txid_wire() for txin, source in zip(tx.inputs, (companion, verifier, parent), strict=True)):
            raise ValueError('parent txid mismatch')
        if prevouts != b''.join(txin.outpoint() for txin in tx.inputs):
            raise ValueError('ordered prevouts differ from the payment')
        previous = parent.outputs[tx.inputs[2].vout]
        if preimage != preimage_all(tx, 2, previous.value, previous.script):
            raise ValueError('holder preimage differs from actual transaction and prevout')
        folder = args.output / generation
        folder.mkdir(parents=True, exist_ok=False)
        for name, value in (('signature', signature), ('companion', funding), ('prevouts', prevouts),
                            ('preimage', preimage)):
            (folder / f'{name}.bin').write_bytes(value)
        print(f'generation {generation}: extracted four fixed fields')


if __name__ == '__main__':
    main()
