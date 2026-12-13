from hashlib import sha256
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'python'), str(ROOT / 'fourthgraph/namespace')]
from bsv_node_view import LocalNodeView, ordered_batch_rpc
from yns_online_policy import OnlinePolicy, OnlinePolicyError, ViewBinding
from yns_cache import CachePolicy
from yns_offchain_watermark import SnapshotWatermarks
from bsv_mosaic_yns_client import YnsClient
from bsv_signed_zone_discovery import NSCache


def block(parent, salt):
    raw = (1).to_bytes(4, 'little') + bytes.fromhex(parent)[::-1] + bytes([salt]) * 32 + bytes(12)
    return sha256(sha256(raw).digest()).digest()[::-1].hex(), raw.hex()


class Node:
    def __init__(self):
        self.genesis = '11' * 32
        self.one, self.h1 = block(self.genesis, 1)
        self.two, self.h2 = block(self.one, 2)
        self.other, self.alt = block(self.one, 3)
        self.branch = [self.genesis, self.one, self.two]
        self.headers = {self.one: self.h1, self.two: self.h2, self.other: self.alt}
        self.calls = 0
        self.hook = None

    def rpc(self, method, *args):
        self.calls += 1
        if self.hook:
            self.hook(method, args)
        if method == 'getblockchaininfo':
            return {'bestblockhash': self.branch[-1], 'blocks': len(self.branch) - 1, 'initialblockdownload': False}
        if method == 'getblockhash':
            return self.branch[args[0]]
        if method == 'getblockheader':
            block_hash, verbose = args
            if not verbose:
                return self.headers[block_hash]
            return {'hash': block_hash, 'height': self.branch.index(block_hash),
                    'confirmations': len(self.branch) - self.branch.index(block_hash), 'num_tx': 1}
        raise AssertionError(method)


class LocalNodeViewTests(unittest.TestCase):
    def setUp(self):
        self.node = Node()
        self.now = 0
        self.policy = OnlinePolicy(clock=lambda: self.now, utc=lambda: (1000+self.now, 1000+self.now),
                                   max_view_age=10, max_utc_width=1, clock_slack=1)
        self.base = {'chain': self.node.genesis, 'rules': '22'*32,
                     'root_outpoint': {'txid': '33'*32, 'vout': 0}, 'fourthgraph': 'approved'}
        self.view = LocalNodeView(policy=self.policy, rpc=self.node.rpc, chain_config=self.base,
                                  checkpoint={'block_hash': self.node.one, 'height': 1})

    def binding(self, target):
        return ViewBinding(self.node.genesis, '33'*32, 0, '22'*32, target, 2)

    def test_ordered_rpc_batch_matches_ids_and_rejects_errors(self):
        calls = [('getblockhash', 0), ('getblockhash', 1)]
        def response(requests):
            self.assertEqual([r['id'] for r in requests], [0, 1])
            return [{'id': 1, 'error': None, 'result': 'b'}, {'id': 0, 'error': None, 'result': 'a'}]
        self.assertEqual(ordered_batch_rpc(response)(calls), ['a', 'b'])
        bad = [
            [{'id': 0, 'error': None, 'result': 'a'}],
            [{'id': 0, 'error': None, 'result': 'a'}, {'id': 0, 'error': None, 'result': 'b'}],
            [{'id': True, 'error': None, 'result': 'a'}, {'id': 0, 'error': None, 'result': 'b'}],
            [{'id': 2, 'error': None, 'result': 'a'}, {'id': 0, 'error': None, 'result': 'b'}],
            [{'id': 1, 'error': {'code': -1}, 'result': None}, {'id': 0, 'error': None, 'result': 'b'}],
            [{'id': 1, 'error': None}, {'id': 0, 'error': None, 'result': 'b'}],
            [{'id': 0, 'error': None, 'result': 'a'}, {'id': 1, 'error': None, 'result': 'b'},
             {'id': 2, 'error': None, 'result': 'c'}],
        ]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                ordered_batch_rpc(lambda _: value)(calls)
        with self.assertRaisesRegex(ValueError, 'batch size'):
            ordered_batch_rpc(lambda _: self.fail('sent oversized batch'))([('m',)] * 257)

    def test_schema_cache_and_same_tip_never_reapprove(self):
        status = self.view.refresh()
        self.assertEqual(status, {'target': self.node.two, 'height': 2})
        config, _ = self.view._current_with_ticket()
        self.assertEqual(self.node.calls, 7)  # 4 base RPCs + 3 per header.
        self.assertEqual(config['view'], {'checkpoint': {'block_hash': self.node.one, 'height': 1},
            'headers': [self.node.h2], 'transaction_counts': {self.node.two: 1},
            'target': self.node.two, 'height': 2})
        ticket, _ = self.policy.begin(self.binding(self.node.two))
        self.now = 9
        self.view.refresh()
        self.policy.finish(ticket)
        self.now = 10
        with self.assertRaises(OnlinePolicyError):
            self.view.refresh()
        self.view.refresh(reapprove=True)
        self.assertEqual(self.view.current()['target'], self.node.two)
        prior, _ = self.policy.begin(self.binding(self.node.two))
        self.policy.revoke()
        with self.assertRaisesRegex(ValueError, 'explicitly reapprove'):
            self.view.refresh()
        self.view.refresh(reapprove=True)
        self.assertEqual(self.view.current()['target'], self.node.two)
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(prior)

    def test_same_tip_after_different_external_approval_is_not_returned(self):
        self.view.refresh()
        self.policy.approve(self.binding(self.node.other))
        with self.assertRaisesRegex(ValueError, 'explicitly reapprove'):
            self.view.refresh()
        with self.assertRaises(ValueError):
            self.view.current()
        with self.assertRaisesRegex(ValueError, 'explicitly reapprove'):
            self.view.refresh()
        self.assertEqual(self.view.refresh(reapprove=True)['target'], self.node.two)

    def test_prior_external_revocation_blocks_even_different_tip(self):
        self.view.refresh()
        self.policy.revoke()
        self.node.branch[-1] = self.node.other
        with self.assertRaisesRegex(ValueError, 'explicitly reapprove'):
            self.view.refresh()
        self.node.branch[-1] = self.node.two
        with self.assertRaisesRegex(ValueError, 'explicitly reapprove'):
            self.view.refresh()
        self.assertEqual(self.view.refresh(reapprove=True)['target'], self.node.two)

    def test_expired_approval_cannot_auto_advance_to_new_tip(self):
        self.view.refresh()
        self.now = 10
        self.node.branch[-1] = self.node.other
        with self.assertRaises(OnlinePolicyError):
            self.view.refresh()
        with self.assertRaisesRegex(ValueError, 'explicitly reapprove'):
            self.view.refresh()
        self.assertEqual(self.view.refresh(reapprove=True)['target'], self.node.other)

    def test_old_approval_expiring_during_tip_read_cannot_auto_advance(self):
        self.view.refresh()
        self.now = 9
        def slow_tip(method, _args):
            if method == 'getblockchaininfo':
                self.node.hook = None
                self.now = 11
                self.node.branch[-1] = self.node.other
        self.node.hook = slow_tip
        with self.assertRaises(OnlinePolicyError):
            self.view.refresh()
        with self.assertRaises(ValueError):
            self.view.current()
        self.assertEqual(self.view.refresh(reapprove=True)['target'], self.node.other)

    def test_old_approval_expiring_after_revoke_cannot_auto_advance(self):
        self.view.refresh()
        self.now = 9
        self.node.branch[-1] = self.node.other
        def slow_header(method, args):
            if method == 'getblockheader' and args[1] is False:
                self.node.hook = None
                self.now = 11
        self.node.hook = slow_header
        with self.assertRaisesRegex(OnlinePolicyError, 'expired before approval'):
            self.view.refresh()
        with self.assertRaises(ValueError):
            self.view.current()
        with self.assertRaisesRegex(ValueError, 'explicitly reapprove'):
            self.view.refresh()
        self.assertEqual(self.view.refresh(reapprove=True)['target'], self.node.other)

    def test_new_adapter_rejects_already_approved_policy(self):
        self.policy.approve(self.binding(self.node.two))
        with self.assertRaisesRegex(ValueError, 'unapproved policy'):
            LocalNodeView(policy=self.policy, rpc=self.node.rpc, chain_config=self.base,
                          checkpoint={'block_hash': self.node.one, 'height': 1})

    def test_other_coordinator_after_construction_requires_explicit_takeover(self):
        self.policy.approve(self.binding(self.node.other))
        with self.assertRaisesRegex(ValueError, 'explicitly reapprove'):
            self.view.refresh()
        self.policy.begin(self.binding(self.node.other))
        self.assertEqual(self.view.refresh(reapprove=True)['target'], self.node.two)

    def test_same_binding_external_reapproval_cannot_reuse_owned_snapshot(self):
        self.view.refresh()
        self.policy.approve(self.binding(self.node.two))
        with self.assertRaisesRegex(ValueError, 'replaced by another coordinator'):
            self.view.current()
        with self.assertRaisesRegex(ValueError, 'explicitly reapprove'):
            self.view.refresh()
        self.policy.begin(self.binding(self.node.two))

    def test_stale_adapter_failure_does_not_revoke_other_adapter(self):
        other = LocalNodeView(policy=self.policy, rpc=self.node.rpc, chain_config=self.base,
                              checkpoint={'block_hash': self.node.one, 'height': 1})
        self.view.refresh()
        ticket, _ = self.policy.begin(self.binding(self.node.two))
        with self.assertRaisesRegex(ValueError, 'explicitly reapprove'):
            other.refresh()
        self.policy.finish(ticket)
        self.assertEqual(self.view.current()['target'], self.node.two)

    def test_other_coordinator_approval_during_failed_read_is_not_revoked(self):
        def approve_other(method, args):
            if method == 'getblockheader' and args[1] is False:
                self.node.hook = None
                self.policy.approve(self.binding(self.node.other))
        self.node.hook = approve_other
        with self.assertRaises(OnlinePolicyError):
            self.view.refresh()
        self.policy.begin(self.binding(self.node.other))
        with self.assertRaises(ValueError):
            self.view.current()

    def test_reorg_and_disconnect_revoke_prior_tickets(self):
        self.view.refresh()
        ticket, _ = self.policy.begin(self.binding(self.node.two))
        self.node.branch[-1] = self.node.other
        self.assertEqual(self.view.refresh()['target'], self.node.other)
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(ticket)
        newer, _ = self.policy.begin(self.binding(self.node.other))
        self.node.hook = lambda *_: (_ for _ in ()).throw(OSError('offline'))
        with self.assertRaises(OSError):
            self.view.refresh()
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(newer)
        with self.assertRaises(ValueError):
            self.view.current()
        self.node.hook = None
        with self.assertRaisesRegex(ValueError, 'explicitly reapprove'):
            self.view.refresh()
        self.assertEqual(self.view.refresh(reapprove=True)['target'], self.node.other)

    def test_tip_change_during_read_fails_closed(self):
        self.view.refresh()
        ticket, _ = self.policy.begin(self.binding(self.node.two))
        def switch(method, args):
            if method == 'getblockheader' and args[1] is False:
                self.node.branch[-1] = self.node.other
        self.node.hook = switch
        with self.assertRaises(ValueError):
            self.view.refresh()
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(ticket)

    def test_external_revocation_during_read_cannot_be_overwritten(self):
        self.view.refresh()
        def revoke(method, args):
            if method == 'getblockheader' and args[1] is False:
                self.node.hook = None
                self.policy.revoke()
        self.node.hook = revoke
        with self.assertRaises((ValueError, OnlinePolicyError)):
            self.view.refresh(reapprove=True)
        with self.assertRaises(ValueError):
            self.view.current()
        with self.assertRaises(OnlinePolicyError):
            self.policy.begin(self.binding(self.node.two))

    def test_swallowed_rpc_reentry_fails_closed_without_deadlock(self):
        self.view.refresh()
        def hook(method, args):
            if method == 'getblockheader' and args[1] is False:
                try:
                    self.view.refresh()
                except ValueError:
                    pass
        self.node.hook = hook
        with self.assertRaisesRegex(ValueError, 'reentered'):
            self.view.refresh()
        self.node.hook = None
        with self.assertRaises(ValueError):
            self.view.current()

    def test_swallowed_clock_reentry_revokes_current_view(self):
        self.view.refresh()
        def clock():
            try:
                self.view.current()
            except ValueError:
                pass
            return self.now
        self.policy.clock = clock
        with self.assertRaises(OnlinePolicyError):
            self.view.current()
        self.policy.clock = lambda: self.now
        with self.assertRaises(ValueError):
            self.view.current()

    def test_swallowed_refresh_reentry_during_approval_revokes_view(self):
        def clock():
            try:
                self.view.refresh()
            except ValueError:
                pass
            return self.now
        self.policy.clock = clock
        with self.assertRaisesRegex(ValueError, 'reentered'):
            self.view.refresh()
        self.policy.clock = lambda: self.now
        with self.assertRaises(ValueError):
            self.view.current()

    def test_current_is_available_while_rpc_is_blocked(self):
        self.view.refresh()
        started, release = Event(), Event()
        def hook(method, _args):
            if method == 'getblockchaininfo':
                started.set()
                if not release.wait(3):
                    raise TimeoutError('test gate')
        self.node.hook = hook
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.view.refresh)
            self.assertTrue(started.wait(3))
            try:
                self.assertEqual(self.view.current()['target'], self.node.two)
                with self.assertRaisesRegex(ValueError, 'busy'):
                    self.view.refresh()
            finally:
                release.set()
            self.assertEqual(future.result(timeout=3)['target'], self.node.two)

    def test_node_cannot_change_transaction_count_for_same_tip(self):
        self.view.refresh()
        def different_count(method, *args):
            result = self.node.rpc(method, *args)
            if method == 'getblockheader' and args[1] is True:
                return result | {'num_tx': 2}
            return result
        self.view.rpc = different_count
        with self.assertRaisesRegex(ValueError, 'changed metadata'):
            self.view.refresh()
        with self.assertRaises(ValueError):
            self.view.current()

    def test_batch_refresh_preserves_all_method_checks_and_handles_advance_reorg(self):
        batches = []
        def batch(calls):
            batches.append(calls)
            return [self.node.rpc(method, *args) for method, *args in calls]
        self.view.rpc_batch = batch
        self.view.batch_size = 2
        self.assertEqual(self.view.refresh()['target'], self.node.two)
        self.assertEqual([len(c) for c in batches], [1, 2])
        self.assertEqual(self.node.calls, 7)
        self.assertEqual(self.view.refresh()['target'], self.node.two)
        # A normal advance reads the entire bounded range, not a stale prefix.
        three, h3 = block(self.node.two, 4)
        self.node.headers[three] = h3
        self.node.branch.append(three)
        self.assertEqual(self.view.refresh()['target'], three)
        # A competing tip revokes the old generation as in the scalar path.
        ticket, _ = self.policy.begin(ViewBinding(self.node.genesis, '33'*32, 0, '22'*32, three, 3))
        alt, ha = block(self.node.two, 5)
        self.node.headers[alt] = ha
        self.node.branch[-1] = alt
        self.assertEqual(self.view.refresh()['target'], alt)
        with self.assertRaises(OnlinePolicyError):
            self.policy.finish(ticket)

    def test_batch_32_headers_keeps_100_checks_in_six_host_calls(self):
        for salt in range(4, 35):
            child, header = block(self.node.branch[-1], salt)
            self.node.headers[child] = header
            self.node.branch.append(child)
        batches, scalar = [], []
        def rpc(method, *args):
            scalar.append(method)
            return self.node.rpc(method, *args)
        def batch(calls):
            batches.append(len(calls))
            return [self.node.rpc(method, *args) for method, *args in calls]
        self.view.rpc, self.view.rpc_batch = rpc, batch
        self.assertEqual(self.view.refresh()['height'], 33)
        self.assertEqual(len(scalar), 4)
        self.assertEqual(batches, [32, 64])
        self.assertEqual(self.node.calls, 100)

    def test_batch_same_tip_count_change_and_invalid_batch_fail_closed(self):
        def batch(calls):
            return [self.node.rpc(method, *args) for method, *args in calls]
        self.view.rpc_batch = batch
        self.view.refresh()
        def changed(calls):
            return [self.node.rpc(method, *args) | {'num_tx': 2}
                    if method == 'getblockheader' and args[1] is True else self.node.rpc(method, *args)
                    for method, *args in calls]
        self.view.rpc_batch = changed
        with self.assertRaisesRegex(ValueError, 'changed metadata'):
            self.view.refresh()
        with self.assertRaises(ValueError):
            self.view.current()
        self.view.rpc_batch = lambda _calls: []
        with self.assertRaisesRegex(ValueError, 'batch response'):
            self.view.refresh(reapprove=True)

    def test_batch_tip_change_during_read_fails_closed(self):
        def batch(calls):
            responses = [self.node.rpc(method, *args) for method, *args in calls]
            if calls and calls[0][0] == 'getblockheader':
                self.node.branch[-1] = self.node.other
            return responses
        self.view.rpc_batch = batch
        with self.assertRaisesRegex(ValueError, 'tip changed'):
            self.view.refresh()
        with self.assertRaises(ValueError):
            self.view.current()

    def test_bad_count_header_checkpoint_and_network_fail_closed(self):
        for alteration in ('count', 'header', 'checkpoint', 'network', 'missing', 'missing_ibd', 'invalid_ibd', 'ibd'):
            with self.subTest(alteration=alteration):
                self.node = Node()
                raw_rpc = self.node.rpc
                def faulty(method, *args):
                    result = raw_rpc(method, *args)
                    if alteration == 'missing_ibd' and method == 'getblockchaininfo':
                        return {key: value for key, value in result.items() if key != 'initialblockdownload'}
                    if alteration == 'invalid_ibd' and method == 'getblockchaininfo':
                        return result | {'initialblockdownload': 'false'}
                    if alteration == 'ibd' and method == 'getblockchaininfo':
                        return result | {'initialblockdownload': True}
                    if alteration == 'count' and method == 'getblockheader' and args[1] is True:
                        return result | {'num_tx': 0}
                    if alteration == 'missing' and method == 'getblockheader' and args[1] is True:
                        return {'hash': result['hash']}
                    if alteration == 'header' and method == 'getblockheader' and args[1] is False:
                        return '00' * 80
                    if alteration == 'checkpoint' and method == 'getblockhash' and args[0] == 1:
                        return 'ff' * 32
                    if alteration == 'network' and method == 'getblockhash' and args[0] == 0:
                        return 'ff' * 32
                    return result
                self.view.rpc = faulty
                with self.assertRaises((ValueError, KeyError)):
                    self.view.refresh()
                with self.assertRaises(ValueError):
                    self.view.current()

    def test_resolve_uses_actual_client_and_requires_same_policy(self):
        status = self.view.refresh()
        self.assertEqual(set(status), {'target', 'height'})
        self.assertEqual(self.view.current(), status)
        with TemporaryDirectory() as temp:
            client = YnsClient(SimpleNamespace(), send=lambda *_: self.fail('unexpected network'),
                allowed_origins=[], ns_cache=NSCache(), watermarks=SnapshotWatermarks(Path(temp) / 'marks.db'),
                cache_policy=CachePolicy(30, 5, 30), online_policy=self.policy)
            with self.assertRaises((KeyError, ValueError)):
                client.resolve({'name': 'api.pay.mo', 'kind': 'A'}, chain_config=status)
            result = self.view.resolve(client, {'name': 'api.pay.mo', 'kind': 'A'})
            self.assertEqual((result['status'], result['target']), ('evidence_unavailable', self.node.two))
            other = OnlinePolicy(clock=lambda: 0, utc=lambda: (1000, 1000), max_view_age=10,
                                 max_utc_width=1, clock_slack=1)
            client._online_policy = other
            with self.assertRaises(ValueError):
                self.view.resolve(client, {'name': 'api.pay.mo', 'kind': 'A'})

    def test_same_hash_other_node_cannot_replace_ticket_before_client_begin(self):
        other_node = Node()
        def other_rpc(method, *args):
            result = other_node.rpc(method, *args)
            if method == 'getblockheader' and args[1] is True:
                return result | {'num_tx': 2}
            return result
        other = LocalNodeView(policy=self.policy, rpc=other_rpc, chain_config=self.base,
                              checkpoint={'block_hash': self.node.one, 'height': 1})
        original = self.view.refresh()
        original_config, _ = self.view._current_with_ticket()
        with TemporaryDirectory() as temp:
            client = YnsClient(SimpleNamespace(), send=lambda *_: self.fail('unexpected network'),
                allowed_origins=[], ns_cache=NSCache(), watermarks=SnapshotWatermarks(Path(temp) / 'marks.db'),
                cache_policy=CachePolicy(30, 5, 30), online_policy=self.policy)
            started, release = Event(), Event()
            real_resolve = client.resolve
            def paused(*args, **kwargs):
                started.set()
                if not release.wait(3):
                    raise TimeoutError('test gate')
                return real_resolve(*args, **kwargs)
            client.resolve = paused
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.view.resolve, client, {'name': 'api.pay.mo', 'kind': 'A'})
                self.assertTrue(started.wait(3))
                try:
                    replacement = other.refresh(reapprove=True)
                    replacement_config, _ = other._current_with_ticket()
                    self.assertEqual(original['target'], replacement['target'])
                    self.assertNotEqual(original_config['view']['transaction_counts'],
                                        replacement_config['view']['transaction_counts'])
                finally:
                    release.set()
                with self.assertRaisesRegex(OnlinePolicyError, 'changed before resolution'):
                    pending.result(timeout=3)


if __name__ == '__main__':
    unittest.main()
