"""Replay NIST ACVP external Pure ML-DSA sigVer vectors."""

import argparse
from functools import partial
import json
from pathlib import Path

from fourthgraph.wallet.ml_dsa.fips204 import ML_DSA_44, PARAMETER_SETS, verify


def script_verdict(key, message, context, signature, *, script_layout="tp2"):
    from script import verify_message_script
    from fourthgraph.bsv.chain_gang import validate_at_heights
    from fourthgraph.bsv.script import asm, push
    from fourthgraph.bsv.transaction import Input, Output, Transaction

    lock = asm('OP_DEPTH OP_2 OP_NUMEQUALVERIFY') + verify_message_script(
        key, len(message), context=context, script_layout=script_layout,
    )
    funding = Transaction((Input(b'\x31' * 32, 0),), (Output(1000, lock),))
    spend = Transaction((Input(funding.txid_wire(), 0, push(message) + push(signature)),), (Output(900, b'\x51'),))
    try:
        validate_at_heights(spend, (funding,), spend_height=4, activation_height=3, utxo_heights=(3,))
    except ValueError as error:
        if 'Error evaluating the script' not in str(error):
            raise
        return False
    return True


def wasm_verifier(package):
    import wasmtime

    abi = json.loads((package / "abi.json").read_bytes())
    if abi["schema"] != "4thgraph.forth-wasm-abi/1":
        raise ValueError("expected a Forth WASM ABI")
    store = wasmtime.Store()
    module = wasmtime.Module.from_file(store.engine, str(package / "contract.wasm"))
    if module.imports:
        raise ValueError("ML-DSA WASM unexpectedly imports host functions")
    exports = wasmtime.Instance(store, module, []).exports(store)
    memory = exports[abi["memory"]["export"]]
    input_base = abi["memory"]["input_base"]

    def verdict(key, message, context, signature):
        buffers = (key, message, signature, context)
        extra = input_base + sum(map(len, buffers)) - memory.data_len(store)
        if extra > 0:
            memory.grow(store, (extra + 65535) // 65536)
        arguments = []
        offset = input_base
        for data in buffers:
            memory.write(store, data, offset)
            arguments.extend((offset, len(data)))
            offset += len(data)
        result = exports["ml-dsa-verify"](store, *arguments)
        if result not in (0, -1):
            raise ValueError("invalid Forth verdict")
        return result == -1

    return verdict


def by_unique_id(records, name):
    indexed = {record[name]: record for record in records}
    if len(indexed) != len(records):
        raise ValueError(f'duplicate ACVP {name}')
    return indexed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('prompt', type=Path)
    parser.add_argument('expected', type=Path)
    target_options = parser.add_mutually_exclusive_group()
    target_options.add_argument('--wasm', type=Path, help='replay the compiled Forth WASM package')
    target_options.add_argument('--script-layout', choices=('tp2', 'tp4'), default='tp2',
                                help='replay the TP2 pointwise or TP4 raw-t1 Script layout (default: tp2)')
    parser.add_argument('--parameter-set', choices=tuple(parameters.name for parameters in PARAMETER_SETS),
                        default=ML_DSA_44.name)
    args = parser.parse_args()
    prompts = json.loads(args.prompt.read_text())
    expected = json.loads(args.expected.read_text())
    for data in (prompts, expected):
        if (data['algorithm'], data['mode'], data['revision']) != ('ML-DSA', 'sigVer', 'FIPS204'):
            raise ValueError('expected an ACVP FIPS 204 sigVer file')
    if prompts['vsId'] != expected['vsId']:
        raise ValueError('ACVP prompt and expected results use different vector sets')

    prompt_groups = by_unique_id(prompts['testGroups'], 'tgId')
    expected_groups = by_unique_id(expected['testGroups'], 'tgId')
    if prompt_groups.keys() != expected_groups.keys():
        raise ValueError('ACVP prompt and expected group IDs differ')
    count = 0
    mismatches = []
    if args.wasm is None:
        actual_verdict = partial(script_verdict, script_layout=args.script_layout)
        target = 'Script (TP4)' if args.script_layout == 'tp4' else 'Script'
    else:
        actual_verdict = wasm_verifier(args.wasm)
        target = 'Forth WASM'
    for group_id, group in prompt_groups.items():
        if (group['parameterSet'], group['signatureInterface'], group.get('preHash')) != (
                args.parameter_set, 'external', 'pure'):
            continue
        cases = by_unique_id(group['tests'], 'tcId')
        verdicts = by_unique_id(expected_groups[group_id]['tests'], 'tcId')
        if cases.keys() != verdicts.keys():
            raise ValueError('ACVP prompt and expected case IDs differ')
        for case_id, case in cases.items():
            key, message, context, signature = (bytes.fromhex(case[field])
                                                for field in ('pk', 'message', 'context', 'signature'))
            reference = verify(key, message, signature, context=context)
            actual = actual_verdict(key, message, context, signature)
            if (reference, actual) != (verdicts[case_id]['testPassed'],) * 2:
                mismatches.append((group_id, case_id))
            count += 1
    if not count:
        raise ValueError(f'no external Pure {args.parameter_set} vectors')
    print(f'{args.parameter_set}: {count - len(mismatches)}/{count} ACVP results matched in Python and {target}')
    if mismatches:
        print(f'Mismatched (group ID, case ID) pairs: {mismatches}')
    return bool(mismatches)


if __name__ == '__main__':
    raise SystemExit(main())
