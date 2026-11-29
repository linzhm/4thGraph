#!/usr/bin/env python3
"""Inspect the existing V2 predicate fragments and offline checker sizes.

This is a local measurement of the selected example, not a transaction or a
consensus benchmark. It uses the existing compiler and Script instruction
iterator; it does not interpret arbitrary scripts or add a new runtime.
"""
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path

import wasmtime

from fourthgraph.bsv.script import OPS, encode_num, script_operations
from fourthgraph.workflow.complex_quadratic import describe
from fourthgraph.workflow.formula_constraints import compile_model
from fourthgraph.workflow.gaussian_certificate import WAT, _digest_bytes, _encode


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-complex-quadratic'
NAMES = {value: name for name, value in OPS.items()}


def disassemble(script):
    """Return complete instruction bytes and offsets, including push data."""
    offset = 0
    result = []
    for instruction in script_operations(script):
        opcode = instruction[0]
        if opcode == 0:
            name = 'OP_0'
        elif 1 <= opcode <= 75:
            name = f'PUSHBYTES_{opcode}'
        elif opcode in (76, 77, 78):
            name = ('OP_PUSHDATA1', 'OP_PUSHDATA2', 'OP_PUSHDATA4')[opcode - 76]
        else:
            name = NAMES.get(opcode, f'UNKNOWN_0x{opcode:02x}')
        result.append({'offset': offset, 'bytes': instruction.hex(), 'opcode': name})
        offset += len(instruction)
    return result


def main():
    source, runtime, _, _, _ = compile_model(EXAMPLE / 'two.json')
    rows = []
    for rule in source['rules']:
        _, residual, predicate = runtime[rule['transition']]
        rows.append({'transition': rule['transition'], 'word': rule['formula'],
                     'input_stack_bottom_to_top': [item['place'] for item in rule['inputs']],
                     'residual_bytes': len(residual), 'predicate_bytes': len(predicate),
                     'predicate_hex': predicate.hex(), 'predicate_sha256': sha256(predicate).hexdigest(),
                     'disassembly': disassemble(predicate)})
    wasm = bytes(wasmtime.wat2wasm(WAT))
    certificate = (EXAMPLE / 'certificates/two-complex.json').read_bytes()
    candidate = (EXAMPLE / 'candidates/i.json').read_bytes()
    _, model, _, _ = describe(EXAMPLE / 'two.json', 'complex')
    parsed_certificate = json.loads(certificate)
    wire = _encode(model, parsed_certificate, _digest_bytes(parsed_certificate['model_sha256'], 'model digest'))
    result = {'schema': '4thgraph.complex-predicate-measurement/1',
              'predicate_source': str(EXAMPLE / 'two.json'), 'predicates': rows,
              'witness': {'status': 'local candidate JSON and development evaluator stack only; no V2 transaction scriptSig exists',
                          'candidate': [0, 1], 'candidate_json_bytes': len(candidate),
                          'stack_bottom_to_top_payload_hex': [encode_num(0).hex(), encode_num(1).hex()],
                          'sizes_are_not_serialized_transaction_witness_bytes': True},
              'certificate': {'path': str(EXAMPLE / 'certificates/two-complex.json'),
                              'json_file_bytes': len(certificate),
                              'json_sha256': sha256(certificate).hexdigest(),
                              'checker_input_wire_bytes': len(wire),
                              'status': 'local fixed root certificate; not an on-chain proof'},
              'checker': {'runtime': 'wasmtime', 'version': version('wasmtime'),
                          'compiled_module_bytes': len(wasm), 'module_sha256': sha256(wasm).hexdigest(),
                          'status': 'offline independent factorization checker; not a locking script'},
              'locking_script': {'status': 'not implemented for this V2 profile', 'bytes': None},
              'scope': {'range_checks': 'declared bounds and valid candidate types checked by host; not emitted into these predicates',
                        'excluded': ['serialized scriptSig', 'joint lock and glue', 'transaction input and output binding',
                                     'signatures or holder authorization', 'WASM checker and certificate',
                                     'BSV Node consensus evidence']}}
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
