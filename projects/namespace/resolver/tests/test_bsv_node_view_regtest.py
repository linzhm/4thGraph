"""Real Apple Container node; opt in with YNS_TEST_LOCAL_NODE_VIEW=1."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from subprocess import CalledProcessError
import subprocess
from time import monotonic
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from hashlib import sha256

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / part) for part in ('python', 'fourthgraph/namespace', 'fourthgraph', 'tools')]
from bsv_node_view import LocalNodeView, ordered_batch_rpc
from replay_transfer_regtest import _node, _regtest_address
from measure_node_view_rpc import MeteredRPC, measure
from yns_online_policy import OnlinePolicy, OnlinePolicyError, ViewBinding
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from yns_offchain_wire import compressed_public_key, make_policy
from bsv_mosaic_yns_client import YnsClient
from bsv_signed_zone_discovery import NSCache
from bsv_signed_overlay_client import loopback_lookup
from test_bsv_signed_overlay_regtest import REQUIRED, OLD, _host, _key, _submit
from test_bsv_unified_overlay_regtest import _config
from zone_regtest import run


def running_node(data_dir):
    inventory = json.loads(subprocess.run(['container', 'list', '--all', '--format', 'json'],
        text=True, capture_output=True, check=True, timeout=15).stdout)
    matches = [item['id'] for item in inventory if item['status']['state'] == 'running' and
               any(Path(mount.get('source', '/')).resolve() == data_dir.resolve()
                   for mount in item['configuration'].get('mounts', []))]
    if len(matches) != 1:
        raise AssertionError('expected exactly one isolated node for this fixture')
    print(json.dumps({'fixture_node': matches[0], 'data_dir': str(data_dir)}), flush=True)
    return matches[0]


@unittest.skipUnless(os.getenv('YNS_TEST_LOCAL_NODE_VIEW') == '1', 'explicit Apple Container regtest opt-in required')
class RealNodeViewTests(unittest.TestCase):
    def test_tip_reorg_midread_and_offline(self):
        with TemporaryDirectory(prefix='yns-node-view-') as temp, _node(Path(temp)) as (raw, _version):
            running_node(Path(temp))
            address = 'mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn'
            def invoke(method, *args):
                result = raw(method, *(str(a).lower() if type(a) is bool else a for a in args))
                return json.loads(result) if method == 'getblockchaininfo' or (
                    method == 'getblockheader' and args[1] is True) else result
            def mine(count, destination=address):
                try:
                    return raw('generatetoaddress', count, destination)
                except CalledProcessError as error:
                    raise AssertionError(f'regtest mine failed: {error.stderr}') from error
            genesis = invoke('getblockhash', 0)
            mine(2)
            checkpoint = {'block_hash': invoke('getblockhash', 1), 'height': 1}
            policy = OnlinePolicy(clock=lambda: 0, utc=lambda: (1000, 1000), max_view_age=60,
                                  max_utc_width=0, clock_slack=0)
            base = {'chain': genesis, 'root_outpoint': {'txid': '33'*32, 'vout': 0}, 'rules': '22'*32}
            # BSV 1.2.3 omits initialblockdownload. This explicit local fixture
            # assertion is not a production synchronisation check.
            adapter = LocalNodeView(policy=policy, rpc=invoke, chain_config=base, checkpoint=checkpoint,
                                    readiness=lambda _info: True)
            first = adapter.refresh()
            ticket, _ = policy.begin(ViewBinding(genesis, '33'*32, 0, '22'*32, first['target'], 2))
            raw('invalidateblock', first['target'])
            alternate = _regtest_address(b'\x01' * 20, lambda x: sha256(sha256(x).digest()).digest())
            mine(1, alternate)
            second = adapter.refresh()
            self.assertNotEqual(first['target'], second['target'])
            self.assertEqual(first['height'], second['height'])
            with self.assertRaises(OnlinePolicyError):
                policy.finish(ticket)
            next_ticket, _ = policy.begin(ViewBinding(genesis, '33'*32, 0, '22'*32, second['target'], 2))
            def change_during_read(method, *args):
                value = invoke(method, *args)
                if method == 'getblockheader' and args[1] is False:
                    mine(1)
                return value
            adapter.rpc = change_during_read
            with self.assertRaises(ValueError):
                adapter.refresh()
            with self.assertRaises(OnlinePolicyError):
                policy.finish(next_ticket)
            adapter.rpc = invoke
            self.assertEqual(adapter.refresh(reapprove=True)['height'], 3)
            adapter.rpc = lambda *_: (_ for _ in ()).throw(OSError('node unavailable'))
            with self.assertRaises(OSError):
                adapter.refresh()
            with self.assertRaises(ValueError):
                adapter.current()

    @unittest.skipUnless(os.getenv('YNS_OVERLAY_PACKAGE_DIR') and all(os.getenv(k) for k in REQUIRED),
                         'provide approved 4thGraph, WASM and Overlay fixture paths')
    def test_real_name_resolution_tracks_node_selected_transfer(self):
        checkout, binary, manifest = (Path(os.environ[name]).resolve() for name in REQUIRED[:3])
        wasm = SimpleNamespace(manifest=manifest, manifest_sha256=os.environ[REQUIRED[3]])
        successor_policy = make_policy(agent_pubkey=compressed_public_key(_key(34)), not_before=1000,
            policy_not_after=1050, max_record_lifetime=30, max_advertised_ttl=20, record_types=['A'])
        with TemporaryDirectory(prefix='yns-node-view-name-') as temp, ExitStack() as stack:
            work = Path(temp)
            node = work / 'node'
            node.mkdir()
            def new_policy():
                return OnlinePolicy(clock=lambda: 0, utc=lambda: (1004, 1004), max_view_age=60,
                                    max_utc_width=0, clock_slack=0)

            policy = new_policy()
            marks = SnapshotWatermarks(work / 'marks.sqlite')
            views, lookups, traffic = [], [], []
            adapter = rpc = endpoint = None

            def send(_origin, question):
                sample = {'operation': question['query'].get('operation', question['service'])}
                traffic.append(sample)
                response = loopback_lookup(endpoint, question)
                sample.update({
                    'request_body_bytes': response['requestBytes'],
                    'response_body_bytes': response['responseBytes'],
                    'outputs': len(response['outputs']),
                })
                return response

            client = YnsClient(wasm, send=send, allowed_origins=[OLD], ns_cache=NSCache(),
                watermarks=marks, cache_policy=CachePolicy(30, 5, 30), online_policy=policy)
            query = {'name': 'api.pay.mo', 'kind': 'A'}

            def lookup(stage, snapshot, *, refresh=False, status='record'):
                traffic.clear()
                start = monotonic()
                result = adapter.resolve(client, query | {'refresh': refresh})
                elapsed = monotonic() - start
                self.assertTrue(all('outputs' in row for row in traffic), 'Overlay request did not complete')
                self.assertEqual(result['status'], status)
                self.assertEqual((result['target'], result['height']), (snapshot['target'], snapshot['height']))
                if status == 'record':
                    self.assertEqual(result['value'], '192.0.2.56')
                    expected = snapshot['child']['lease_outpoint']
                    self.assertEqual(result['control_outpoint'], f"{expected['txid']}:{expected['vout']}")
                else:
                    self.assertNotIn('value', result)
                    self.assertNotIn('control_outpoint', result)
                self.assertEqual(rpc.take(), [], 'resolver unexpectedly consulted node RPC')
                lookups.append({
                    'stage': stage, 'result': result['status'], 'target': result['target'],
                    'height': result['height'], 'control_outpoint': result.get('control_outpoint'),
                    'ns_source': result.get('ns_source'), 'requests': list(traffic),
                    'request_body_bytes': sum(row['request_body_bytes'] for row in traffic),
                    'response_body_bytes': sum(row['response_body_bytes'] for row in traffic),
                    'wall_ms': round(elapsed * 1000, 3),
                })
                return result

            def observe(phase, snapshot, _raw):
                nonlocal adapter, rpc, endpoint
                if phase not in ('before_child_transfer', 'after_child_transfer'):
                    return
                config = _config(checkout, wasm, snapshot, snapshot)
                initial = adapter is None
                if initial:
                    rpc = MeteredRPC(running_node(node), (node / 'regtest' / '.cookie').read_bytes().strip())
                    base = {key: value for key, value in config['chain_config'].items() if key != 'view'}
                    adapter = LocalNodeView(policy=policy, rpc=rpc, chain_config=base,
                        checkpoint=snapshot['checkpoint'], readiness=lambda _info: True)
                views.append(measure(adapter, rpc, phase, len(snapshot['headers'])))
                self.assertEqual(adapter.current(), {key: snapshot[key] for key in ('target', 'height')})
                if initial:
                    # Independent adapters measure batching from the same
                    # checkpoint and view bootstrap from known genesis.
                    for scenario, checkpoint in (
                        ('batch_known_checkpoint', snapshot['checkpoint']),
                        ('batch_known_genesis', {'block_hash': base['chain'], 'height': 0}),
                    ):
                        candidate = LocalNodeView(policy=new_policy(), rpc=rpc,
                            rpc_batch=ordered_batch_rpc(rpc.send_batch), chain_config=base,
                            checkpoint=checkpoint, readiness=lambda _info: True)
                        views.append(measure(candidate, rpc, scenario, snapshot['height'] - checkpoint['height']))
                        self.assertEqual(candidate.current(), adapter.current())
                else:
                    lookup('new_view_old_provider', snapshot, status='evidence_unavailable')
                    self.assertEqual([(row['operation'], row['outputs']) for row in traffic], [('route', 0)])
                _, endpoint = _host(stack, work / phase, config)
                _submit(endpoint, config['route']['child']['beef'])
                lookup('cold' if initial else 'new_view_new_provider', snapshot)
                self.assertTrue(traffic)
                self.assertEqual(lookup('warm' if initial else 'new_view_warm', snapshot)['ns_source'], 'cache')
                self.assertEqual(traffic, [])
                if initial:
                    lookup('explicit_refresh', snapshot, refresh=True)
                    self.assertTrue(traffic)
            run(checkout, binary, node, child_successor_policy=successor_policy,
                child_static_a='192.0.2.56', child_bid=True, on_node_view=observe)
            self.assertEqual([row['stage'] for row in lookups], ['cold', 'warm', 'explicit_refresh',
                'new_view_old_provider', 'new_view_new_provider', 'new_view_warm'])
            self.assertNotEqual(lookups[0]['target'], lookups[4]['target'])
            self.assertNotEqual(lookups[0]['control_outpoint'], lookups[4]['control_outpoint'])
            if report := os.getenv('YNS_NODE_VIEW_RESOLUTION_REPORT'):
                module = json.loads(manifest.read_bytes())['components']['state']['module']
                Path(report).write_text(json.dumps({
                    'scope': 'local fixed-slot on-chain Zone fixture',
                    'node_view_http': views, 'overlay_lookup_bodies': lookups,
                    'zone_artifact': {'manifest_bytes': manifest.stat().st_size,
                                      'wasm_bytes': module['bytes'], 'wasm_sha256': module['sha256']},
                    'full_node_initial_sync_measured': False,
                }, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    unittest.main()
