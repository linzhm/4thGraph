#!/usr/bin/env python3
"""Measure actual local-node JSON-RPC HTTP traffic for LocalNodeView.

Starts and cleans up only its own Apple Container regtest node. Does not use
bitcoin-cli output as a proxy for JSON-RPC wire size. The node and HTTP client
are inside the same isolated container; container-exec overhead is included in
the observed wall time. This is not a production latency benchmark.
"""
import base64
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'python'), str(ROOT / 'fourthgraph/namespace'), str(ROOT / 'fourthgraph')]
from bsv_node_view import LocalNodeView
from replay_transfer_regtest import NODE_IMAGE, _node
from yns_online_policy import OnlinePolicy

# BSV 1.2.3 regtest defaults to this port. Its cookie never appears in stdout,
# argv, or the resulting measurement. RPC operates on container loopback only.
PORT = 18332
SCRIPT = r'''set -eu
cookie=$(tr -d '\n' < /data/regtest/.cookie | base64 | tr -d '\n')
body=$(printf %s "$1" | base64 -d)
exec 3<>/dev/tcp/127.0.0.1/18332
printf 'POST / HTTP/1.1\r\nHost: 127.0.0.1:18332\r\nContent-Type: application/json\r\nAuthorization: Basic %s\r\nConnection: close\r\nContent-Length: %s\r\n\r\n%s' "$cookie" "${#body}" "$body" >&3
cat <&3'''


class MeteredRPC:
    def __init__(self, name, cookie):
        self.name, self.cookie = name, cookie
        self.samples = []

    def __call__(self, method, *args):
        value = self._exchange({'jsonrpc': '1.0', 'id': 'yns', 'method': method, 'params': args}, method, 1)
        if value.get('id') != 'yns' or value.get('error') is not None:
            raise ValueError('node JSON-RPC error')
        return value['result']

    def send_batch(self, requests):
        """Meter one exchange before ordered_batch_rpc validates its results."""
        return self._exchange(requests, 'batch', len(requests))

    def _exchange(self, request, method, method_count):
        body = json.dumps(request, separators=(',', ':')).encode()
        header = (b'POST / HTTP/1.1\r\nHost: 127.0.0.1:18332\r\nContent-Type: application/json\r\n'
                  + b'Authorization: Basic ' + base64.b64encode(self.cookie)
                  + b'\r\nConnection: close\r\nContent-Length: ' + str(len(body)).encode() + b'\r\n\r\n')
        start = monotonic()
        result = subprocess.run(['container', 'exec', self.name, 'bash', '-c', SCRIPT, 'rpc',
                                 base64.b64encode(body).decode()], capture_output=True, timeout=30, check=True)
        elapsed = monotonic() - start
        response_header, response_body = result.stdout.split(b'\r\n\r\n', 1)
        lines = response_header.split(b'\r\n')
        if not lines[0].startswith(b'HTTP/1.1 200 '):
            raise ValueError('unexpected node HTTP status')
        fields = dict(line.split(b':', 1) for line in lines[1:])
        lengths = {k.lower(): v.strip() for k, v in fields.items()}
        if lengths.get(b'transfer-encoding', b'').lower() == b'chunked':
            remaining, decoded = response_body, bytearray()
            while True:
                size_line, remaining = remaining.split(b'\r\n', 1)
                size = int(size_line.split(b';', 1)[0], 16)
                if size == 0:
                    if remaining != b'\r\n':
                        raise ValueError('unsupported HTTP chunk trailers')
                    break
                chunk, remaining = remaining[:size], remaining[size:]
                if len(chunk) != size or not remaining.startswith(b'\r\n'):
                    raise ValueError('invalid HTTP chunk')
                decoded.extend(chunk)
                remaining = remaining[2:]
            payload = bytes(decoded)
        elif int(lengths[b'content-length']) == len(response_body):
            payload = response_body
        else:
            raise ValueError('unexpected node HTTP framing')
        self.samples.append({'method': method, 'request_header': len(header), 'request_body': len(body),
                             'response_header': len(response_header) + 4, 'response_body': len(response_body),
                             'elapsed_ms': elapsed * 1000, 'method_count': method_count})
        return json.loads(payload)

    def take(self):
        result, self.samples = self.samples, []
        return result


def measure(adapter, rpc, scenario, expected_r):
    rpc.take()
    start = monotonic()
    view = adapter.refresh()
    elapsed = monotonic() - start
    samples = rpc.take()
    method_count = sum(sample['method_count'] for sample in samples)
    if method_count != 4 + 3 * expected_r:
        raise AssertionError('unexpected RPC count')
    config, _ = adapter._current_with_ticket()  # benchmark serialization, not a public API
    if len(config['view']['headers']) != expected_r:
        raise AssertionError('unexpected header range')
    methods = {}
    dimensions = ('request_header', 'request_body', 'response_header', 'response_body')
    for sample in samples:
        aggregate = methods.setdefault(sample['method'], {'calls': 0, **{k: 0 for k in dimensions}})
        aggregate['calls'] += 1
        for k in dimensions:
            aggregate[k] += sample[k]
    return {'scenario': scenario, 'R': expected_r, 'height': view['height'], 'rpc_calls': method_count,
            'http_exchanges': len(samples),
            **{k + '_bytes': sum(s[k] for s in samples) for k in dimensions},
            'wall_ms': round(elapsed * 1000, 1),
            'sum_container_exec_ms': round(sum(s['elapsed_ms'] for s in samples), 1),
            'serialized_view_json_bytes': len(json.dumps(config['view'], separators=(',', ':')).encode()),
            'methods': methods}


def main():
    result = {'node_image': NODE_IMAGE,
              'transport': 'HTTP/1.1 on isolated node loopback; bytes exclude TCP/IP and container transport',
              'timing': 'wall time includes one Apple Container exec per RPC; not production network latency',
              'checkpoint': 'independently supplied regtest genesis; no header sync/bootstrap measured',
              'readiness': 'fixture explicitly assumes node ready; not an independent production assessment',
              'workload': 'coinbase-only blocks; transaction counts and verbose metadata may affect byte sizes',
              'scenarios': []}
    startup = monotonic()
    with TemporaryDirectory(prefix='yns-node-view-cost-') as temporary:
        directory = Path(temporary)
        name = []
        with _node(directory, on_name=name.append) as (cli, version):
            result['node_startup_ms'] = round((monotonic() - startup) * 1000, 1)
            result['node_version'] = version
            rpc = MeteredRPC(name[0], (directory / 'regtest' / '.cookie').read_bytes().strip())
            genesis = rpc('getblockhash', 0)
            rpc.take()
            def new_adapter():
                policy = OnlinePolicy(clock=lambda: 0, utc=lambda: (1000, 1000), max_view_age=60,
                                      max_utc_width=0, clock_slack=0)
                return LocalNodeView(policy=policy, rpc=rpc,
                    chain_config={'chain': genesis, 'root_outpoint': {'txid': '33' * 32, 'vout': 0},
                                  'rules': '22' * 32}, checkpoint={'block_hash': genesis, 'height': 0},
                    readiness=lambda _: True)
            adapter = new_adapter()
            address = 'mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn'
            result['scenarios'].append(measure(adapter, rpc, 'cold', 0))
            previous = 0
            for height in (1, 8, 32):
                cli('generatetoaddress', height - previous, address)
                result['scenarios'].append(measure(adapter, rpc, 'new-tip', height))
                result['scenarios'].append(measure(adapter, rpc, 'unchanged-tip', height))
                result['scenarios'].append(measure(new_adapter(), rpc, 'cold', height))
                previous = height
                print('completed R=' + str(height), file=sys.stderr, flush=True)
            cli('generatetoaddress', 1, address)
            result['scenarios'].append(measure(adapter, rpc, 'one-new-block', 33))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
