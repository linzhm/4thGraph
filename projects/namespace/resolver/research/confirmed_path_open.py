#!/usr/bin/env python3
"""Mined Path-to-legacy-OPEN experiment; public fixture keys and isolated regtest only.

This runner approves a test-only newer 4thGraph revision; YNS production code
continues to pin its own older revision. It does not implement parent authority,
Lease delivery, currentness, chain selection, or the 1/16 auction.
"""
import argparse
import importlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
TEST_REV = 'c945f6a560833085dfbe4f8487c487025b4cc73a'


def _run_isolated(checkout, data, artifact=None):
    if __name__ != '__main__':
        raise RuntimeError('test revision may only be approved in a dedicated worker process')
    sys.path[:0] = [str(ROOT / 'python'), str(ROOT / 'fourthgraph'), str(ROOT / 'fourthgraph/paired_auction')]
    import yns_namespace
    from yns_beef import export_beef_v1, verify_beef_v1
    from yns_gossip import ConfirmedEvents
    from yns_path_source import PathPolicy, verify_path_allocation
    from replay_transfer_regtest import _mine, _node, _regtest_address, _require
    from root_regtest import _key, _funding_signer, _header, broadcast
    # This is a standalone test's source policy, not a change to the YNS pin.
    yns_namespace.FOURTHGRAPH_REVISION = TEST_REV
    with yns_namespace.approved_session(checkout):
        ns = yns_namespace.load_namespace(checkout)
        path_api = importlib.import_module('namespace_project.path')
        miner, sponsor, bidder = _key(1), _key(7), _key(5)
        (data / 'bitcoin.conf').write_text('checknonfinalfreq=200\n', encoding='utf-8')
        with _node(data) as (rpc, version):
            genesis = rpc('getblockhash', 0)
            program = ns.compile_root(chain_id=bytes.fromhex(genesis), payout_hash=_key(17)[2], credential_amount=22000)
            tx, script, payments = program.pair.tx, program.pair.script, program.pair.payments
            path = path_api.compile_path(tx.Output(program.pair.credential_amount, program.free_lock))
            address = _regtest_address(miner[2], tx.hash256)
            _mine(rpc, address, 101)
            checkpoint = {'block_hash': rpc('getbestblockhash'), 'height': int(rpc('getblockcount'))}
            h1 = _header(rpc, rpc('getblockhash', 1))
            _require(h1['num_tx'] == 1, 'expected isolated coinbase')
            coinbase = tx.Transaction.parse(bytes.fromhex(rpc('getrawtransaction', h1['merkleroot'], 'false')))
            locks = payments.p2pk_lock(sponsor[1])
            outputs = (path.path(path_api.PathState()), tx.Output(30000, locks), tx.Output(30000, locks),
                       path.free_output, tx.Output(110000, locks), tx.Output(110000, locks))
            change = coinbase.outputs[0].value - sum(o.value for o in outputs) - 10000
            outputs += (tx.Output(change, payments.p2pkh_lock(miner[2])),)
            funding = tx.Transaction((tx.Input(coinbase.txid_wire(), 0),), outputs)
            digest = tx.hash256(tx.preimage_forkid(funding, 0, coinbase.outputs[0].value, coinbase.outputs[0].script, 0x41))
            funding = funding.with_script(0, _funding_signer(miner, script.push, pubkey=True)(coinbase, funding, 0, digest))
            rows, events = {}, {}
            def publish(name, transaction):
                broadcast(rpc, transaction)
                block = _mine(rpc, address)
                info = _header(rpc, block)
                proof = json.loads(rpc('getmerkleproof2', block, transaction.txid(), 'true'))
                raw = transaction.serialize().hex()
                _require(proof['target'] == block and proof['txOrId'] == raw, 'wrong point proof')
                rows[name] = {'txid': transaction.txid(), 'height': info['height'], 'block_hash': block,
                              'transaction_hex': raw, 'bytes': len(raw)//2}
                events[name] = {'transaction_hex': raw, 'block_hash': block, 'position': proof['index'],
                                'siblings': [node for node in proof['nodes'] if node != '*']}
            publish('root', funding)
            signer = _funding_signer(sponsor, script.push)
            m0 = path.candidate(funding, 0, funding, 1, 'm')
            m = path.sign(m0, funding, funding, 'm', signer, min_fee=1, max_fee=10000)
            publish('m', m)
            mo0 = path.candidate(m, 2, funding, 2, 'o')
            mo = path.sign(mo0, m, funding, 'o', signer, min_fee=1, max_fee=10000)
            publish('mo', mo)
            def opening(parent, free_vout, fund_vout):
                state = program.first_state(parent, bidder[2], bytes(32), 100000, vout=free_vout)
                candidate = program.opening(parent, funding, state, free_vout=free_vout, funding_vout=fund_vout)
                signed = program.opening_witness(candidate, parent, funding, signer, state)
                _require(signed.outputs == program.pair.pair_outputs(state), 'wrong complete OPEN outputs')
                return signed
            real_open = opening(mo, 0, 4)
            publish('open', real_open)
            fake_open = opening(funding, 3, 5)
            publish('fake_open', fake_open)
            target = rpc('getbestblockhash')
            headers, counts = [], {}
            for height in range(checkpoint['height'] + 1, int(rpc('getblockcount')) + 1):
                block = rpc('getblockhash', height)
                headers.append(rpc('getblockheader', block, 'false'))
                counts[block] = _header(rpc, block)['num_tx']
            producer, verifier = (ConfirmedEvents(checkpoint, checkout) for _ in range(2))
            for feed in (producer, verifier): feed.register_branch(headers, counts, target=target)
            for name in rows:
                _require(producer.ingest(events[name])['txid'] == rows[name]['txid'], 'wrong confirmed event')
            path_keys = ('root', 'm', 'mo')
            delivery_keys = (*path_keys, 'open')
            all_keys = (*path_keys, 'open', 'fake_open')
            path_beef = export_beef_v1(producer, target=target, txids=[rows[k]['txid'] for k in path_keys])
            delivery_beef = export_beef_v1(producer, target=target, txids=[rows[k]['txid'] for k in delivery_keys])
            full_beef = export_beef_v1(producer, target=target, txids=[rows[k]['txid'] for k in all_keys])
            selected = verify_beef_v1(full_beef, verifier, target=target, expected_txids=[rows[k]['txid'] for k in all_keys])
            selected_txs = {tx.Transaction.parse(bytes.fromhex(e['transaction_hex'])).txid(): tx.Transaction.parse(bytes.fromhex(e['transaction_hex'])) for e in selected}
            policy = PathPolicy(path.code, path.path_amount, path.free_output)
            root_point = {'txid': funding.txid(), 'vout': 0}
            start = perf_counter()
            result = verify_path_allocation(path_beef, verifier, target=target, root_outpoint=root_point,
                                            label='mo', steps=[m.txid(), mo.txid()], policy=policy)
            elapsed = (perf_counter() - start) * 1000
            expected = result['free_outpoint']
            _require(expected == {'txid': mo.txid(), 'vout': 0}, 'incorrect actual Free source')
            combined = verify_path_allocation(full_beef, verifier, target=target, root_outpoint=root_point,
                                              label='mo', steps=[m.txid(), mo.txid()], policy=policy)
            _require(combined['free_outpoint'] == expected, 'combined BEEF changes sourced Free')
            real_actual = selected_txs[real_open.txid()].inputs[0]
            fake_actual = selected_txs[fake_open.txid()].inputs[0]
            def matches(item): return {'txid': item.txid[::-1].hex(), 'vout': item.vout} == expected
            def require_sourced_open(opening_tx):
                # Both the actual opening bytes and the Path allocation come
                # from a BEEF checked under the same selected target above.
                _require(matches(opening_tx.inputs[0]), 'OPEN did not spend the sourced Free')
                _require(opening_tx.outputs == program.pair.pair_outputs(
                    program.first_state(mo, bidder[2], bytes(32), 100000)), 'OPEN delivery outputs differ')
            require_sourced_open(selected_txs[real_open.txid()])
            try:
                require_sourced_open(selected_txs[fake_open.txid()])
            except ValueError as error:
                _require('did not spend the sourced Free' in str(error), 'fake OPEN failed for the wrong reason')
            else:
                raise ValueError('same-script fake OPEN was accepted as sourced')
            _require(matches(real_actual) and not matches(fake_actual), 'unexpected OPEN outpoints')
            _require(funding.outputs[3] == mo.outputs[0], 'counterfeit Free not same output')
            # Measure the full source-plus-OPEN client check. The OPEN output
            # comparison and selected input binding are local fixture checks;
            # they are not a general-purpose YNS resolution API.
            start = perf_counter()
            delivered = verify_path_allocation(delivery_beef, verifier, target=target, root_outpoint=root_point,
                                                label='mo', steps=[m.txid(), mo.txid()], policy=policy)
            delivery_events = verify_beef_v1(delivery_beef, verifier, target=target,
                                              expected_txids=[rows[k]['txid'] for k in delivery_keys])
            open_tx = tx.Transaction.parse(bytes.fromhex(delivery_events[-1]['transaction_hex']))
            _require(delivered['free_outpoint'] == expected and matches(open_tx.inputs[0])
                     and open_tx.outputs == real_open.outputs, 'delivery proof or outputs differ')
            delivery_ms = (perf_counter() - start) * 1000
            try:
                verify_path_allocation(full_beef, verifier, target=target, root_outpoint=root_point,
                                       label='mo', steps=[m.txid(), fake_open.txid()], policy=policy)
            except ValueError as error:
                _require('actual Path' in str(error), f'fake step failed for unexpected reason: {error}')
            else: raise ValueError('fake transaction accepted as Path step')
            if artifact is not None:
                archive = {'schema': 'yns.confirmed-character-path-open/1', 'test_revision': TEST_REV,
                           'genesis': genesis, 'checkpoint': checkpoint, 'target': target,
                           'headers': headers, 'transaction_counts': counts,
                           'root_outpoint': root_point, 'transactions': {k: rows[k]['txid'] for k in all_keys},
                           'beef_hex': full_beef.hex()}
                artifact.write_text(json.dumps(archive, separators=(',', ':')) + '\n', encoding='utf-8')
            return {'status':'pass', 'scope':'locally pinned Path root through mined m/mo Free and old fixed 10% OPEN; not parent authorization, Lease, currentness or 1/16 auction',
                    'node':version, 'fourthgraph_test_revision':TEST_REV, 'checkpoint':checkpoint, 'target':target,
                    'chain_headers':len(headers), 'included_transactions':{k:{p:v for p,v in row.items() if p != 'transaction_hex'} for k,row in rows.items()},
                    'path_beef_bytes':len(path_beef), 'path_beef_transactions':len(path_keys),
                    'path_and_open_beef_bytes':len(delivery_beef), 'path_and_open_beef_transactions':len(delivery_keys),
                    'full_beef_bytes_with_both_openings':len(full_beef), 'full_beef_transactions':len(all_keys),
                    'path_verify_ms_approved_session':round(elapsed, 3), 'real_open_input_matches_path_free':True,
                    'path_and_open_verify_ms_approved_session':round(delivery_ms, 3),
                    'same_script_fake_open_mined':True, 'fake_open_input_matches_path_free':False,
                    'fake_step_rejected':True, 'view_bootstrap_bytes_included':False}


def run(checkout, data, artifact=None):
    """Run the test in a fresh interpreter without changing the host policy."""
    command = [sys.executable, str(Path(__file__).resolve()), '--worker',
               '--checkout', str(Path(checkout).resolve()), '--data-dir', str(Path(data).resolve())]
    if artifact is not None:
        command.extend(['--artifact', str(Path(artifact).resolve())])
    completed = subprocess.run(command, text=True, capture_output=True, check=True, timeout=300)
    return json.loads(completed.stdout)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--checkout', required=True, type=Path)
    parser.add_argument('--artifact', type=Path, help='optional test-only BEEF and view archive')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--data-dir', type=Path, help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.worker:
        if args.data_dir is None:
            parser.error('worker requires an isolated data directory')
        result = _run_isolated(args.checkout.resolve(), args.data_dir.resolve(), args.artifact)
    else:
        if args.data_dir is not None:
            parser.error('data directory is reserved for workers')
        with TemporaryDirectory(prefix='yns-confirmed-path-') as folder:
            result = run(args.checkout.resolve(), Path(folder), args.artifact)
    print(json.dumps(result, indent=2))
if __name__ == '__main__': main()
