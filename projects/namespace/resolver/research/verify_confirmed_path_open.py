#!/usr/bin/env python3
"""Replay a recorded fixture; its Path root and header view are test trust inputs."""
import argparse
import importlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
TEST_REV = 'c945f6a560833085dfbe4f8487c487025b4cc73a'


def _run_isolated(checkout, fixture):
    if __name__ != '__main__':
        raise RuntimeError('test revision may only be approved in a dedicated worker process')
    sys.path[:0] = [str(ROOT / 'python'), str(ROOT / 'fourthgraph'), str(ROOT / 'fourthgraph/paired_auction')]
    import yns_namespace
    from yns_beef import verify_beef_v1
    from yns_gossip import ConfirmedEvents
    from yns_path_source import PathPolicy, verify_path_allocation
    from replay_transfer_regtest import _require
    from root_regtest import _key
    data = json.loads(fixture.read_text(encoding='utf-8'))
    _require(data['schema'] == 'yns.confirmed-character-path-open/1' and data['test_revision'] == TEST_REV,
             'unexpected test fixture')
    yns_namespace.FOURTHGRAPH_REVISION = TEST_REV
    with yns_namespace.approved_session(checkout):
        ns = yns_namespace.load_namespace(checkout)
        path_api = importlib.import_module('namespace_project.path')
        program = ns.compile_root(chain_id=bytes.fromhex(data['genesis']), payout_hash=_key(17)[2], credential_amount=22000)
        tx = program.pair.tx
        path = path_api.compile_path(tx.Output(program.pair.credential_amount, program.free_lock))
        feed = ConfirmedEvents(data['checkpoint'], checkout)
        feed.register_branch(data['headers'], data['transaction_counts'], target=data['target'])
        names = ('root', 'm', 'mo', 'open', 'fake_open')
        ids = data['transactions']
        beef = bytes.fromhex(data['beef_hex'])
        events = verify_beef_v1(beef, feed, target=data['target'], expected_txids=[ids[k] for k in names])
        entries = {tx.Transaction.parse(bytes.fromhex(e['transaction_hex'])).txid():
                   tx.Transaction.parse(bytes.fromhex(e['transaction_hex'])) for e in events}
        result = verify_path_allocation(beef, feed, target=data['target'], root_outpoint=data['root_outpoint'],
            label='mo', steps=[ids['m'], ids['mo']], policy=PathPolicy(path.code, path.path_amount, path.free_output))
        _require(result['free_outpoint'] == {'txid': ids['mo'], 'vout': 0}, 'wrong verified Free')
        real, fake, mo, root = (entries[ids[name]] for name in ('open', 'fake_open', 'mo', 'root'))
        def sourced(opening):
            i = opening.inputs[0]
            _require({'txid': i.txid[::-1].hex(), 'vout': i.vout} == result['free_outpoint'],
                     'OPEN did not spend sourced Free')
            expected = program.first_state(mo, _key(5)[2], bytes(32), 100000)
            _require(opening.outputs == program.pair.pair_outputs(expected), 'OPEN output mismatch')
        sourced(real)
        _require(root.outputs[3] == mo.outputs[0], 'fake is not same Free output')
        try:
            sourced(fake)
        except ValueError as error:
            _require('did not spend sourced Free' in str(error), 'unexpected fake failure')
        else:
            raise ValueError('fake OPEN accepted as sourced')
        return {'status': 'pass', 'tx_count': len(events), 'beef_bytes': len(beef),
                'scope': 'archived BEEF replay with fixture-approved Path root and selected view; no consensus or currentness',
                'real_open_sourced': True, 'same_script_fake_open_rejected': True}

def run(checkout, fixture):
    """Replay in a fresh interpreter without changing the host policy."""
    completed = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker',
                                '--checkout', str(Path(checkout).resolve()),
                                '--fixture', str(Path(fixture).resolve())],
                               text=True, capture_output=True, check=True, timeout=120)
    return json.loads(completed.stdout)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--checkout', required=True, type=Path)
    parser.add_argument('--fixture', required=True, type=Path)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    result = (_run_isolated(args.checkout.resolve(), args.fixture) if args.worker
              else run(args.checkout.resolve(), args.fixture))
    print(json.dumps(result, indent=2))
