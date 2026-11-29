"""Replay the documented counter contract on a fresh isolated BSV regtest."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
from types import SimpleNamespace

from fourthgraph._paths import CHECKOUT
from fourthgraph.benchmark.cases import native_coin
from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.contract_frontend import parse_contract
from fourthgraph.replay.workflow import Replay
from fourthgraph.workflow.contract_counter import compile_counter
from fourthgraph.workflow.protocol import UTXO


SOURCE = CHECKOUT / 'projects/workflow-examples/contract-counter.fth'
COUNTER_VALUE = 1_020_000
COUNTER_FEE = 1000


def replay(source=SOURCE):
    engine = chain_metadata()
    if engine['commit'] != CONTEXT_PIN:
        raise ValueError('counter replay requires the pinned chain-gang build')
    node = Node(os.environ['REGTEST_URL'], os.environ['REGTEST_COOKIE'])
    if node.call('getblockcount', []) or node.call('getconnectioncount', []):
        raise ValueError('counter replay requires a fresh peerless regtest')
    activation = int(os.environ['SCRIPT_LAB_CHRONICLE_HEIGHT'])
    runner = Replay(node, 1, 'chronicle-v2', activation)
    contract = parse_contract(source.read_bytes().decode('utf-8'), entry='COUNTER', source_path=source)
    owner = runner.keys.public['alice']
    initial = compile_counter(contract, state=0, owner_key=owner, fee_sats=COUNTER_FEE)
    coin = native_coin('forth/contract-counter/funding', COUNTER_VALUE + 10_000, p2pk=True)
    bootstrap = runner.fund(2, coin=coin)
    deployment = SimpleNamespace(version=2, root=Output(COUNTER_VALUE, initial.script))
    parent, deploy_record = runner.deploy(deployment, bootstrap, 0, coin=coin)
    foreign, foreign_record = runner.deploy(deployment, bootstrap, 1, coin=coin)

    def draft(lock, prev, state):
        output = Output(prev.outputs[0].value - COUNTER_FEE, lock.successor(state))
        return Transaction((Input(prev.txid_wire(), 0),), (output,), version=2)

    def signed(lock, prev, tx, signer):
        return lock.seal(prev, tx, lambda request: runner.keys.sign(replace(request, authorizer=signer)))

    good = draft(initial, parent, 1)
    valid = signed(initial, parent, good, 'alice')
    wrong_state = signed(initial, parent, draft(initial, parent, 2), 'alice')
    wrong_owner = signed(initial, parent, good, 'bob')
    wrong_prev = replace(valid, inputs=(replace(valid.inputs[0], txid=foreign.txid_wire()),))
    rejected = {
        'wrong_successor': runner.record(wrong_state, (UTXO(parent, 0),), expected=False),
        'wrong_holder': runner.record(wrong_owner, (UTXO(parent, 0),), expected=False),
        'replayed_witness_other_parent': runner.record(wrong_prev, (UTXO(foreign, 0),), expected=False),
    }
    for name, result in rejected.items():
        error = result['chain_gang']['error']
        if not isinstance(error, str) or not is_chain_gang_script_rejection(ValueError(error)):
            raise ValueError(f'{name}: chain-gang did not report a recognized Script rejection: {error!r}')
    first = runner.record(valid, (UTXO(parent, 0),))
    second_lock = compile_counter(contract, state=1, owner_key=owner, fee_sats=COUNTER_FEE)
    if valid.outputs[0].script != second_lock.script:
        raise ValueError('first successor differs from the independently compiled state-1 lock')
    second_tx = signed(second_lock, valid, draft(second_lock, valid, 2), 'alice')
    second = runner.record(second_tx, (UTXO(valid, 0),))
    return {
        'source': str(source),
        'source_sha256': contract.source_sha256,
        'engine': engine,
        'node_version': node.version,
        'profile': os.environ['SCRIPT_LAB_REGTEST_PROFILE'],
        'chronicle_activation_height': activation,
        'fee_sats_per_step': COUNTER_FEE,
        'test_keys_only': True,
        'bootstrap_raw': bootstrap.serialize().hex(),
        'deployment': deploy_record,
        'foreign_deployment': foreign_record,
        'steps': [first, second],
        'negative_controls': rejected,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = replay(args.source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    print(args.output)


if __name__ == '__main__':
    main()
