#!/usr/bin/env python3
"""Project one operator-selected node's checked view into a local Overlay lease."""

from argparse import ArgumentParser
from base64 import b64encode
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re
from secrets import token_hex
import signal
from time import monotonic, sleep, time, time_ns

from bsv_node_view import LocalNodeView, ordered_batch_rpc
from bsv_signed_overlay_backend import MAX_CONFIG_BYTES
from bsv_zone_io import decode, json_bytes, read_bounded, save_atomic
from yns_online_policy import OnlinePolicy
from yns_outpoint_observation import _reject_constant, _unique_object


OVERLAY_APPROVAL_SCHEMA = 'yns.overlay-node-approval/1'
MAX_OVERLAY_APPROVAL_LEASE_MS = 120_000
MAX_OVERLAY_APPROVAL_BYTES = MAX_CONFIG_BYTES + 512
_VIEW_FIELDS = {'checkpoint', 'headers', 'transaction_counts', 'target', 'height'}
_LEASE_FIELDS = {'schema', 'view', 'generation', 'not_after_ms'}
_GENERATION = re.compile(r'[0-9a-f]{32}')
_RPC_URL = re.compile(r'http://127\.0\.0\.1:([1-9][0-9]{0,4})/?')
_RPC_FAILURES = (OSError, HTTPException, ValueError, KeyError, TypeError)


def _now_ms():
    return time_ns() // 1_000_000


def read_overlay_approval(path):
    """Read a live leased approval or the previous static local-view format."""
    document = decode(read_bounded(path, MAX_OVERLAY_APPROVAL_BYTES))
    if type(document) is dict and document.keys() == _VIEW_FIELDS:
        return document, None
    if (type(document) is not dict or document.keys() != _LEASE_FIELDS
            or document['schema'] != OVERLAY_APPROVAL_SCHEMA):
        raise ValueError('no valid Overlay node approval')
    view, generation, not_after = document['view'], document['generation'], document['not_after_ms']
    if (type(view) is not dict or view.keys() != _VIEW_FIELDS or type(generation) is not str
            or _GENERATION.fullmatch(generation) is None or type(not_after) is not int
            or not 0 < not_after - _now_ms() <= MAX_OVERLAY_APPROVAL_LEASE_MS):
        raise ValueError('invalid or expired Overlay node approval')
    return view, generation


class NodeApprovalPublisher:
    """Single writer for the local approval file, independent of peer recovery.

    A failed poll revokes approval. Subsequent polls independently check the
    operator-selected node again. They can reapprove after a healthy read under
    the same readiness policy. The file lease uses the host's UTC clock and is
    bounded by the in-process view policy's remaining approval age.
    """

    def __init__(self, adapter, path, *, lease_ms=10_000):
        if not isinstance(adapter, LocalNodeView):
            raise ValueError('approval publisher requires a LocalNodeView')
        if type(lease_ms) is not int or not 1 <= lease_ms <= MAX_OVERLAY_APPROVAL_LEASE_MS:
            raise ValueError('invalid Overlay node approval lease')
        self.adapter, self.path, self.lease_ms = adapter, Path(path), lease_ms
        self._deadline = None
        self._generation = None
        self._policy_generation = None
        self._reapprove = False
        self._last_view = self._last_view_deadline = None

    def _revoke_file(self):
        self._deadline = self._generation = self._policy_generation = None
        save_atomic(self.path, b'null\n')

    def revoke(self):
        """Remove approval for both external lookups and in-process tickets."""
        try:
            self._revoke_file()
        finally:
            self._reapprove = True
            self.adapter.invalidate()

    def poll(self):
        """Publish only a checked tip, fencing any displaced view before fetch."""
        try:
            if self._deadline is None:
                self._revoke_file()
            elif self._deadline <= _now_ms():
                self.revoke()
            self.adapter.refresh(reapprove=self._reapprove, on_revoke=self._revoke_file)
            self._reapprove = False
            now = _now_ms()
            view, policy_generation, tick, remaining = self.adapter.approved_snapshot()
            view_deadline = tick + remaining
            previous = self._last_view
            if previous is not None and (previous['target'], previous['height']) == (view['target'], view['height']):
                if previous != view:
                    raise ValueError('node changed metadata for the previously published tip')
                view_deadline = min(view_deadline, self._last_view_deadline)
                if tick >= view_deadline:
                    raise ValueError('previously published node tip is too old')
            deadline = now + int(min(self.lease_ms, (view_deadline - tick) * 1000))
            checked_at = _now_ms()
            if not now <= checked_at < deadline:
                raise ValueError('node approval expired before publication')
            previous_deadline = self._deadline
            preserve_generation = (previous_deadline is not None and checked_at < previous_deadline
                                   and self._policy_generation == policy_generation)
            approval = {'schema': OVERLAY_APPROVAL_SCHEMA, 'view': view, 'not_after_ms': deadline,
                        'generation': self._generation if preserve_generation else token_hex(16)}
            encoded = json_bytes(approval)
            if len(encoded) > MAX_OVERLAY_APPROVAL_BYTES:
                raise ValueError('node approval exceeds the Overlay file limit')
            save_atomic(self.path, encoded)
            published_at = _now_ms()
            if not checked_at <= published_at < deadline:
                raise ValueError('node approval expired during publication')
            if preserve_generation and published_at >= previous_deadline:
                # An expiry observed by the host is sticky for that generation.
                # The durable replacement can finish after the prior deadline.
                approval['generation'] = token_hex(16)
                save_atomic(self.path, json_bytes(approval))
                if not published_at <= _now_ms() < deadline:
                    raise ValueError('node approval expired during publication')
            self._generation = approval['generation']
            self._deadline, self._policy_generation = deadline, policy_generation
            self._last_view, self._last_view_deadline = view, view_deadline
            return {'status': 'approved', 'target': view['target'], 'height': view['height']}
        except _RPC_FAILURES as error:
            self.revoke()
            return {'status': 'unavailable', 'target': None, 'height': None, 'reason': str(error)[:256]}


class _CookieRPC:
    """Bounded local JSON-RPC transport. Credentials stay in the local process."""

    request_limit = 64 * 1024
    timeout = 4

    def __init__(self, url, cookie):
        match = _RPC_URL.fullmatch(url)
        if match is None or int(match[1]) > 65535:
            raise ValueError('expected a loopback node URL http://127.0.0.1:PORT')
        self.port, self.cookie = int(match[1]), cookie

    def __call__(self, method, *params):
        result = self.exchange({'jsonrpc': '1.0', 'id': 'yns', 'method': method, 'params': params})
        if (type(result) is not dict or result.get('id') != 'yns' or 'error' not in result
                or result['error'] is not None or 'result' not in result):
            raise ValueError('node JSON-RPC request failed')
        return result['result']

    def exchange(self, request):
        credential = read_bounded(self.cookie, 1024).strip()
        if b':' not in credential or any(not 32 < byte < 127 for byte in credential):
            raise ValueError('invalid node RPC cookie')
        connection = HTTPConnection('127.0.0.1', self.port, timeout=self.timeout)
        try:
            body = json_bytes(request)
            if len(body) > self.request_limit:
                raise ValueError('node JSON-RPC request exceeds the byte limit')
            connection.request('POST', '/', body, {'Content-Type': 'application/json',
                'Authorization': 'Basic ' + b64encode(credential).decode('ascii')})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise ValueError('node JSON-RPC HTTP request failed')
                raw = response.read(MAX_CONFIG_BYTES + 1)
                if len(raw) > MAX_CONFIG_BYTES:
                    raise ValueError('node JSON-RPC response exceeds the byte limit')
            return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        finally:
            connection.close()


def _regtest_readiness(info):
    # BSV 1.2.3 regtest may omit IBD status. This override selects regtest only.
    return info.get('chain') == 'regtest' and info.get('initialblockdownload', False) is False


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('config', type=Path, help='local Overlay provider configuration')
    parser.add_argument('approval', type=Path, help='local Overlay approval file to publish')
    parser.add_argument('--rpc-url', required=True)
    parser.add_argument('--rpc-cookie', type=Path, required=True)
    parser.add_argument('--interval', type=float, default=1)
    parser.add_argument('--lease-ms', type=int, default=10_000)
    parser.add_argument('--max-view-age', type=float, default=300)
    parser.add_argument('--assume-ready-regtest', action='store_true')
    args = parser.parse_args()
    if not 0.1 <= args.interval < args.lease_ms / 1000:
        parser.error('poll interval must be at least 0.1 seconds and shorter than the lease')
    if args.approval.resolve() in (args.config.resolve(), args.rpc_cookie.resolve()):
        parser.error('approval must have a separate path from the configuration and RPC cookie')
    config = decode(read_bounded(args.config, MAX_CONFIG_BYTES))
    rpc = _CookieRPC(args.rpc_url, args.rpc_cookie)
    policy = OnlinePolicy(clock=monotonic, utc=lambda: (time(), time()), max_view_age=args.max_view_age,
                          max_utc_width=0.5, clock_slack=1)
    base = {key: config[key] for key in ('chain', 'root_outpoint', 'rules')}
    adapter = LocalNodeView(policy=policy, rpc=rpc, chain_config=base, checkpoint=config['view']['checkpoint'],
                            readiness=_regtest_readiness if args.assume_ready_regtest else None,
                            rpc_batch=ordered_batch_rpc(rpc.exchange))
    publisher = NodeApprovalPublisher(adapter, args.approval, lease_ms=args.lease_ms)

    def stop(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    last = None
    try:
        while True:
            result = publisher.poll()
            if result != last:
                print(json_bytes(result).decode('ascii'), flush=True)
                last = result
            sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        publisher.revoke()


if __name__ == '__main__':
    main()
