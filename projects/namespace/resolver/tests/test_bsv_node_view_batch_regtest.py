"""Actual JSON-RPC batch against an isolated Apple Container BSV node."""
import base64
import http.client
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'python'), str(ROOT / 'fourthgraph/namespace'),
                str(ROOT / 'fourthgraph'), str(ROOT / 'tools')]
from bsv_node_view import LocalNodeView, ordered_batch_rpc
from measure_node_view_rpc import MeteredRPC, SCRIPT
from replay_transfer_regtest import _node
from yns_online_policy import OnlinePolicy


class _Socket:
    def __init__(self, raw):
        self.raw = raw

    def makefile(self, *_args, **_kwargs):
        return io.BytesIO(self.raw)


@unittest.skipUnless(os.getenv('YNS_TEST_LOCAL_NODE_VIEW') == '1', 'Apple Container regtest opt-in required')
class NodeBatchTest(unittest.TestCase):
    def test_real_node_batch_refresh(self):
        with TemporaryDirectory(prefix='yns-batch-view-') as tmp:
            directory, name = Path(tmp), []
            with _node(directory, on_name=name.append) as (cli, _version):
                rpc = MeteredRPC(name[0], (directory / 'regtest' / '.cookie').read_bytes().strip())
                genesis = rpc('getblockhash', 0)
                cli('generatetoaddress', 8, 'mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn')
                batches = []
                def send(requests):
                    body = json.dumps(requests, separators=(',', ':')).encode()
                    proc = subprocess.run(['container', 'exec', name[0], 'bash', '-c', SCRIPT, 'rpc',
                        base64.b64encode(body).decode()], capture_output=True, timeout=30, check=True)
                    response = http.client.HTTPResponse(_Socket(proc.stdout))
                    response.begin()
                    if response.status != 200:
                        raise ValueError('node HTTP error')
                    batches.append(len(requests))
                    return json.loads(response.read())
                policy = OnlinePolicy(clock=lambda: 0, utc=lambda: (1000, 1000), max_view_age=60,
                                      max_utc_width=0, clock_slack=0)
                view = LocalNodeView(policy=policy, rpc=rpc, rpc_batch=ordered_batch_rpc(send), batch_size=64,
                    chain_config={'chain': genesis, 'root_outpoint': {'txid': '33'*32, 'vout': 0}, 'rules': '22'*32},
                    checkpoint={'block_hash': genesis, 'height': 0}, readiness=lambda _: True)
                first = view.refresh()
                self.assertEqual(view.refresh(), first)
                self.assertEqual(first['height'], 8)
                self.assertEqual(batches, [8, 16, 8, 16])
                self.assertEqual(len(view._current_with_ticket()[0]['view']['headers']), 8)


if __name__ == '__main__':
    unittest.main()
