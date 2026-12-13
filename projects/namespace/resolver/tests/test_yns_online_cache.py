"""Policy-clock cache and actual resolution path; real signatures/SQLite."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest import TestCase
from unittest.mock import patch

import test_yns_online_client as fixture
from bsv_mosaic_yns_client import YnsClient
from bsv_signed_zone_discovery import DiscoveryResult
from yns_cache import CachePolicy
from yns_online_policy import OnlinePolicyError, ViewBinding


class CacheNS(fixture.NS):
    def invalidate_outpoint(self, _outpoint): pass


class OnlineCacheTests(TestCase):
    def setUp(self):
        fixture.OnlineClientTests.setUp(self)
        self.policy.max_view_age = 100
    candidate = fixture.OnlineClientTests.candidate
    packet = fixture.OnlineClientTests.packet
    response = fixture.OnlineClientTests.response

    def client(self, send, *, ttl=30):
        return YnsClient(None, send=send, allowed_origins=['https://first.yns.test', 'https://second.yns.test'],
                         ns_cache=CacheNS(), watermarks=self.store, cache_policy=CachePolicy(ttl, ttl, ttl),
                         online_policy=self.policy)

    def config(self):
        return {'chain': self.head.chain, 'root_outpoint': self.head.context['namespace_root'],
                'rules': self.head.rules, 'view': {'target': self.head.target, 'height': self.head.height}}

    def bootstrap(self, count):
        def call(chain, domain, send, origin, cache):
            count.append(origin)
            return self.head, {}, 140000, DiscoveryResult((), origin)
        return patch('bsv_mosaic_yns_client._fixed_slot_route', side_effect=call)

    def test_cold_chain_config_and_warm_hit_have_no_network(self):
        traffic, routes, packet = [], [], self.packet(2)
        def send(origin, question):
            traffic.append(question['query']['operation'])
            return self.response(packet)
        client = self.client(send)
        query = {'name': 'api.pay.mo', 'kind': 'A'}
        with self.bootstrap(routes):
            first = client.resolve(query, chain_config=self.config())
            self.assertEqual((first['sequence'], first['ttl']), (2, 10))
            self.tick += 1.25; self.utc += 1.25
            second = client.resolve(query, chain_config=self.config())
        self.assertEqual((second['ns_source'], second['sequence'], second['ttl']), ('cache', 2, 8))
        self.assertEqual((len(routes), traffic), (1, ['record']))

    def test_refresh_reverifies_same_digest_but_hit_does_not_extend(self):
        calls, packet = [], self.packet(2)
        def send(*_):
            calls.append(1)
            return self.response(packet)
        client, q = self.client(send), {'name': 'api.pay.mo', 'kind': 'A'}
        first = client.resolve(q, authority=self.head)
        self.tick += 4; self.utc += 4
        hit = client.resolve(q, authority=self.head)
        self.assertEqual((first['ttl'], hit['ttl'], len(calls)), (10, 6, 1))
        refreshed = client.resolve(q | {'refresh': True}, authority=self.head)
        self.assertEqual((refreshed['snapshot_digest'], len(calls)), (first['snapshot_digest'], 2))
        # A new verification may establish a new TTL, limited by absolute UTC.
        self.tick += 5; self.utc += 5
        renewed = client.resolve(q, authority=self.head)
        self.assertEqual((renewed['ns_source'], renewed['ttl'], len(calls)), ('cache', 5, 2))

    def test_refresh_after_expired_cache_rebuilds_equal_digest(self):
        calls, packet = [], self.packet(2)
        def send(*_):
            calls.append(1); return self.response(packet)
        client, q = self.client(send, ttl=2), {'name': 'api.pay.mo', 'kind': 'A'}
        client.resolve(q, authority=self.head)
        self.tick += 2; self.utc += 2
        refreshed = client.resolve(q, authority=self.head)
        self.assertEqual((refreshed['ttl'], len(calls)), (2, 2))
        self.tick += .5; self.utc += .5
        self.assertEqual(client.resolve(q, authority=self.head)['ns_source'], 'cache')
        self.assertEqual(len(calls), 2)

    def test_final_slow_db_past_precise_cache_deadline_is_miss(self):
        packet = self.packet(2)
        fail = [False]
        def send(*_):
            if fail[0]: raise OSError('offline')
            return self.response(packet)
        client, q = self.client(send, ttl=2), {'name': 'api.pay.mo', 'kind': 'A'}
        client.resolve(q, authority=self.head)
        fail[0] = True
        read = self.store.lookup
        fired = [False]
        def slow(scope):
            result = read(scope)
            if not fired[0]:
                fired[0] = True; self.tick += 2.01; self.utc += 2.01
            return result
        with patch.object(self.store, 'lookup', side_effect=slow):
            got = client.resolve(q, authority=self.head)
        self.assertEqual(got['status'], 'evidence_unavailable')

    def test_slow_cache_inspection_past_deadline_is_miss(self):
        packet, offline = self.packet(2), [False]
        def send(*_):
            if offline[0]: raise OSError('offline')
            return self.response(packet)
        client, q = self.client(send, ttl=2), {'name': 'api.pay.mo', 'kind': 'A'}
        client.resolve(q, authority=self.head)
        offline[0] = True
        inspect = client._online_cache.inspect_online
        def slow(*args, **kwargs):
            result = inspect(*args, **kwargs)
            self.tick += 2.01; self.utc += 2.01
            return result
        with patch.object(client._online_cache, 'inspect_online', side_effect=slow):
            got = client.resolve(q, authority=self.head)
        self.assertEqual(got['status'], 'evidence_unavailable')

    def test_zero_first_ttl_is_not_cached(self):
        packet, calls = self.packet(2), []
        def send(*_):
            calls.append(1)
            if len(calls) == 1:
                self.tick += 1.1; self.utc += 1.1
            return self.response(packet)
        client, q = self.client(send, ttl=1), {'name': 'api.pay.mo', 'kind': 'A'}
        first = client.resolve(q, authority=self.head)
        self.assertEqual(first['ttl'], 0)
        client.resolve(q, authority=self.head)
        self.assertEqual(len(calls), 2)

    def test_invalidation_during_network_prevents_answer_watermark_and_cache(self):
        packet, ready, resume = self.packet(2), Barrier(2, timeout=5), Barrier(2, timeout=5)
        def send(*_): ready.wait(); resume.wait(); return self.response(packet)
        client = self.client(send)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(client.resolve, {'name': 'api.pay.mo', 'kind': 'A'},
                                 authority=self.head)
            ready.wait(); client.invalidate_outpoint(self.head.control_outpoint); resume.wait()
            with self.assertRaises(OnlinePolicyError): future.result(timeout=5)
        self.assertIsNone(self.store.lookup(self.candidate(2).scope))
        self.assertIsNone(client._online_cache)

    def test_same_height_reapproval_and_refresh_force_route(self):
        routes, traffic, packet = [], [], self.packet(2)
        def send(*_): traffic.append(1); return self.response(packet)
        client, q = self.client(send), {'name': 'api.pay.mo', 'kind': 'A'}
        with self.bootstrap(routes):
            client.resolve(q, chain_config=self.config())
            client.resolve(q, chain_config=self.config())
            client.resolve(q | {'refresh': True}, chain_config=self.config())
            self.policy.approve(self.binding)
            client.resolve(q, chain_config=self.config())
        self.assertEqual((len(routes), len(traffic)), (3, 3))

    def test_known_newer_watermark_prevents_old_cache_answer(self):
        old, new = self.packet(2), self.packet(3, root='dd'*32, value='192.0.2.3')
        packet, calls = [old], []
        def send(*_): calls.append(1); return self.response(packet[0])
        client, q = self.client(send), {'name': 'api.pay.mo', 'kind': 'A'}
        client.resolve(q, authority=self.head)
        newest = self.candidate(3, root='dd'*32, value='192.0.2.3')
        from bsv_online_admission import admit_one
        ticket, _ = self.policy.begin(self.binding)
        self.assertEqual(admit_one(self.policy, self.store, ticket, newest), 'accepted')
        packet[0] = new
        got = client.resolve(q, authority=self.head)
        self.assertEqual((got['sequence'], got['value'], len(calls)), (3, '192.0.2.3', 2))

    def test_invalidation_during_db_read_rejects_old_hit(self):
        packet = self.packet(2)
        client, q = self.client(lambda *_: self.response(packet)), {'name': 'api.pay.mo', 'kind': 'A'}
        client.resolve(q, authority=self.head)
        ready, resume = Barrier(2, timeout=5), Barrier(2, timeout=5)
        entered = Event()
        read = self.store.lookup
        def delayed(scope):
            result = read(scope); ready.wait(); resume.wait(); return result
        def invalidate():
            entered.set(); client.invalidate_outpoint(self.head.control_outpoint)
        with patch.object(self.store, 'lookup', side_effect=delayed):
            with ThreadPoolExecutor(max_workers=2) as pool:
                hit = pool.submit(client.resolve, q, authority=self.head)
                ready.wait()
                invalidation = pool.submit(invalidate)
                self.assertTrue(entered.wait(2))
                resume.wait()
                with self.assertRaises(OnlinePolicyError): hit.result(timeout=5)
                invalidation.result(timeout=5)
        self.assertIsNone(client._online_cache)

    def test_reentrant_invalidation_during_policy_clock_cannot_return_cache(self):
        packet = self.packet(2)
        client, q = self.client(lambda *_: self.response(packet)), {'name': 'api.pay.mo', 'kind': 'A'}
        client.resolve(q, authority=self.head)
        count = [0]
        def clock():
            count[0] += 1
            if count[0] == 2:
                try: client.invalidate_outpoint(self.head.control_outpoint)
                except OnlinePolicyError: pass
            return self.tick
        self.policy.clock = clock
        with self.assertRaises(OnlinePolicyError):
            client.resolve(q, authority=self.head)
        self.assertIsNone(client._online_cache)

    def test_invalidated_authority_requires_reapproval_and_new_route(self):
        routes, packet = [], self.packet(2)
        client, q = self.client(lambda *_: self.response(packet)), {'name': 'api.pay.mo', 'kind': 'A'}
        with self.bootstrap(routes):
            client.resolve(q, chain_config=self.config())
            client.invalidate_outpoint(self.head.parent_outpoint)
            with self.assertRaises(OnlinePolicyError):
                client.resolve(q, chain_config=self.config())
            self.policy.approve(self.binding)
            client.resolve(q, chain_config=self.config())
        self.assertEqual(len(routes), 2)

    def test_two_clients_share_revocation_and_must_refetch(self):
        packet, calls = self.packet(2), []
        def send(*_): calls.append(1); return self.response(packet)
        a, b, q = self.client(send), self.client(send), {'name': 'api.pay.mo', 'kind': 'A'}
        a.resolve(q, authority=self.head)
        b.resolve(q, authority=self.head)
        self.assertEqual(len(calls), 2)
        a.invalidate_outpoint(self.head.control_outpoint)
        with self.assertRaises(OnlinePolicyError):
            b.resolve(q, authority=self.head)
        self.policy.approve(self.binding)
        b.resolve(q, authority=self.head)
        self.assertEqual(len(calls), 3)

    def test_two_clients_same_watermark_database_share_seen_sequence(self):
        old, new = self.packet(1), self.packet(2, root='dd'*32)
        a = self.client(lambda *_: self.response(new))
        b = self.client(lambda *_: self.response(old))
        q = {'name': 'api.pay.mo', 'kind': 'A'}
        self.assertEqual(b.resolve(q, authority=self.head)['sequence'], 1)
        self.assertEqual(a.resolve(q, authority=self.head)['sequence'], 2)
        self.assertEqual(b.resolve(q, authority=self.head)['status'], 'rollback')

    def test_shared_policy_does_not_share_different_watermark_databases(self):
        from pathlib import Path
        from yns_offchain_watermark import SnapshotWatermarks
        old, new = self.packet(1), self.packet(2, root='dd'*32)
        a = self.client(lambda *_: self.response(new))
        b = YnsClient(None, send=lambda *_: self.response(old), allowed_origins=['https://first.yns.test'],
                      ns_cache=CacheNS(), watermarks=SnapshotWatermarks(Path(self.tmp.name) / 'independent.sqlite'),
                      cache_policy=CachePolicy(30, 30, 30), online_policy=self.policy)
        q = {'name': 'api.pay.mo', 'kind': 'A'}
        self.assertEqual(b.resolve(q, authority=self.head)['sequence'], 1)
        self.assertEqual(a.resolve(q, authority=self.head)['sequence'], 2)
        later = b.resolve(q, authority=self.head)
        self.assertEqual((later['sequence'], later['ns_source']), (1, 'cache'))

    def test_unqueried_bound_client_revokes_shared_policy(self):
        packet = self.packet(2)
        a, b = self.client(lambda *_: self.response(packet)), self.client(lambda *_: self.response(packet))
        q = {'name': 'api.pay.mo', 'kind': 'A'}
        b.resolve(q, authority=self.head)
        a.invalidate_outpoint(self.head.control_outpoint)
        with self.assertRaises(OnlinePolicyError):
            b.resolve(q, authority=self.head)

    def test_online_policy_must_be_bound_at_construction(self):
        with self.assertRaises(TypeError):
            YnsClient(None, send=lambda *_: None, allowed_origins=['https://first.yns.test'],
                      ns_cache=CacheNS(), watermarks=self.store, cache_policy=CachePolicy(1, 1, 1))
        with self.assertRaisesRegex(ValueError, 'online policy'):
            YnsClient(None, send=lambda *_: None, allowed_origins=['https://first.yns.test'],
                      ns_cache=CacheNS(), watermarks=self.store, cache_policy=CachePolicy(1, 1, 1), online_policy=None)

    def test_delayed_old_network_result_does_not_overwrite_newer_cache(self):
        old, new = self.packet(2), self.packet(3, root='dd'*32, value='192.0.2.3')
        ready, resume = Barrier(2, timeout=5), Barrier(2, timeout=5)
        paused = [False]
        def send(_origin, _question):
            if not paused[0]:
                paused[0] = True
                ready.wait(); resume.wait()
                return self.response(old)
            return self.response(new)
        client, q = self.client(send), {'name': 'api.pay.mo', 'kind': 'A'}
        with ThreadPoolExecutor(max_workers=1) as pool:
            older = pool.submit(client.resolve, q, authority=self.head)
            ready.wait()
            self.assertEqual(client.resolve(q, authority=self.head)['sequence'], 3)
            resume.wait()
            self.assertEqual(older.result(timeout=5)['sequence'], 3)
        self.assertEqual(client.resolve(q, authority=self.head)['sequence'], 3)


if __name__ == '__main__':
    import unittest; unittest.main()
