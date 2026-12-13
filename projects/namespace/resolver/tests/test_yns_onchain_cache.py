"""Guarded on-chain Zone answer cache; synthetic authority/openings."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

import test_yns_online_cache as fixture
from bsv_online_admission import authority_binding
from yns_online_policy import OnlinePolicyError


class OnchainCacheTests(TestCase):
    setUp = fixture.OnlineCacheTests.setUp
    client = fixture.OnlineCacheTests.client
    packet = fixture.OnlineCacheTests.packet
    response = fixture.OnlineCacheTests.response
    config = fixture.OnlineCacheTests.config
    def test_absence_is_cached_only_until_its_exact_deadline(self):
        head, calls, offline = replace(self.head, policy_value=None), [], [False]
        def send(*_):
            calls.append(1)
            if offline[0]: raise OSError('offline')
            return {'outputs': [{'txid': '03'*32, 'outputIndex': 0,
                                 'context': {'status': 'ready', 'proof': {}}}], 'responseBytes': 100}
        client, q = self.client(send, ttl=2), {'name': 'missing.pay.mo', 'kind': 'A'}
        with patch('bsv_signed_overlay_client._wasm', return_value={'value': None}):
            self.assertEqual(client.resolve(q, authority=head)['status'], 'record_absent')
            self.tick += 1; self.utc += 1
            self.assertEqual(client.resolve(q, authority=head)['ns_source'], 'cache')
            self.assertEqual(len(calls), 1)
            self.tick += 1; self.utc += 1; offline[0] = True
            self.assertEqual(client.resolve(q, authority=head)['status'], 'evidence_unavailable')

    def test_invalidation_clears_onchain_cache_and_requires_view_reapproval(self):
        head, calls = replace(self.head, policy_value=None), []
        def send(*_):
            calls.append(1)
            return {'outputs': [{'txid': '03'*32, 'outputIndex': 0,
                                 'context': {'status': 'ready', 'proof': {}}}], 'responseBytes': 100}
        client, q = self.client(send), {'name': 'api.pay.mo', 'kind': 'A'}
        with patch('bsv_signed_overlay_client._wasm', return_value={'value': '192.0.2.9'}):
            client.resolve(q, authority=head)
            client.invalidate_outpoint(head.parent_outpoint)
            with self.assertRaises(OnlinePolicyError): client.resolve(q, authority=head)
            self.policy.approve(self.binding)
            client.resolve(q, authority=head)
        self.assertEqual(len(calls), 2)

    def test_onchain_cache_slow_final_inspection_cannot_return_expired(self):
        head, offline = replace(self.head, policy_value=None), [False]
        def send(*_):
            if offline[0]: raise OSError('offline')
            return {'outputs': [{'txid': '03'*32, 'outputIndex': 0,
                                 'context': {'status': 'ready', 'proof': {}}}], 'responseBytes': 100}
        client, q = self.client(send, ttl=2), {'name': 'api.pay.mo', 'kind': 'A'}
        with patch('bsv_signed_overlay_client._wasm', return_value={'value': '192.0.2.9'}):
            client.resolve(q, authority=head)
            offline[0] = True
            cache = client._online_onchain_cache
            peek, calls = cache.peek, [0]
            def slow(key):
                result = peek(key)
                calls[0] += 1
                if calls[0] == 2:
                    self.tick += 2.1; self.utc += 2.1
                return result
            with patch.object(cache, 'peek', side_effect=slow):
                self.assertEqual(client.resolve(q, authority=head)['status'], 'evidence_unavailable')

    def test_onchain_cold_then_zero_network_cache_and_refresh(self):
        head = replace(self.head, policy_value=None)
        calls, routes = [], []
        def send(origin, question):
            calls.append(question['query']['operation'])
            return {'outputs': [{'txid': '03'*32, 'outputIndex': 0,
                                 'context': {'status': 'ready', 'proof': {'value': '192.0.2.9'}}}],
                    'responseBytes': 100}
        client, q = self.client(send), {'name': 'api.pay.mo', 'kind': 'A'}
        def boot(chain, domain, send, origin, cache):
            routes.append(origin)
            return head, {}, 1, fixture.DiscoveryResult((), origin)
        with patch('bsv_mosaic_yns_client._fixed_slot_route', side_effect=boot), \
             patch('bsv_signed_overlay_client._wasm', side_effect=lambda _c, _op, **kw: {'value': kw['proof']['value']}):
            first = client.resolve(q, chain_config=self.config())
            self.assertEqual((first['status'], first['value']), ('record', '192.0.2.9'))
            self.tick += 1; self.utc += 1
            second = client.resolve(q, chain_config=self.config())
            self.assertEqual((second['ns_source'], second['ttl'], second['sources']), ('cache', 29, []))
            self.assertEqual((len(routes), len(calls)), (1, 1))
            third = client.resolve(q | {'refresh': True}, chain_config=self.config())
            self.assertEqual(third['status'], 'record')
            self.assertEqual((len(routes), len(calls)), (2, 2))

    def test_new_generation_invalidates_both_cache_modes(self):
        signed, head = self.packet(2), replace(self.head, policy_value=None)
        client, q = self.client(lambda *_: self.response(signed)), {'name': 'api.pay.mo', 'kind': 'A'}
        client.resolve(q, authority=self.head)
        self.assertIsNotNone(client._online_cache.peek_online(next(iter(client._online_keys))))
        self.policy.approve(authority_binding(head))
        def plain(*_):
            return {'outputs': [{'txid': '03'*32, 'outputIndex': 0,
                                 'context': {'status': 'ready', 'proof': {'value': '192.0.2.9'}}}],
                    'responseBytes': 100}
        client.send = plain
        with patch('bsv_signed_overlay_client._wasm', return_value={'value': '192.0.2.9'}):
            self.assertEqual(client.resolve(q, authority=head)['value'], '192.0.2.9')
        self.assertEqual(len(client._online_keys), 0)
        self.assertEqual(len(client._online_onchain_keys), 1)
        self.policy.approve(self.binding)
        client.send = lambda *_: self.response(signed)
        self.assertEqual(client.resolve(q, authority=self.head)['sequence'], 2)
        self.assertEqual(len(client._online_onchain_keys), 0)
        self.assertEqual(len(client._online_keys), 1)
