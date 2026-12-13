"""Actual YnsClient+BRC-24 path, real signatures, synthetic authority/SMT."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest
from unittest.mock import patch

import test_yns_online_admission as fixture
from bsv_mosaic_yns_client import YnsClient
from yns_cache import CachePolicy
from yns_offchain_wire import sign_snapshot
from yns_online_policy import OnlinePolicyError, ViewBinding
from bsv_signed_zone_discovery import DiscoveryResult
from bsv_signed_overlay_client import resolve_record


class NS:
    def get(self, _authority): return ()


class OnlineClientTests(fixture.AdmissionTests):
    def packet(self, sequence, *, root='cc'*32, value='192.0.2.1', not_after=130):
        return {'authorization': self.auth,
                'snapshot': sign_snapshot(self.auth, zone_root=root, sequence=sequence,
                        not_before=110, not_after=not_after, ttl=10, agent_key=self.agent),
                'proof': {'root': root, 'value': value}}

    def client(self, send):
        return YnsClient(None, send=send, allowed_origins=['https://first.yns.test', 'https://second.yns.test'],
                         ns_cache=NS(), watermarks=self.store, cache_policy=CachePolicy(30, 5, 30),
                         online_policy=self.policy)

    def response(self, packet):
        return {'outputs': [{'txid': '03'*32, 'outputIndex': 0,
                             'context': {'status': 'ready', 'packet': packet}}], 'responseBytes': 100}

    def test_candidate_collector_is_pure_and_has_no_unguarded_switch(self):
        packet = self.packet(2)
        result = resolve_record(None, self.head, 'api.pay.mo', 'A', send=lambda *_: self.response(packet),
            allowed_origins=['https://first.yns.test'], ns_cache=NS(), watermarks=self.store,
            time_low=111, time_high=111)
        self.assertEqual(result['candidates'][0].sequence, 2)
        self.assertIsNone(self.store.lookup(result['candidates'][0].scope))
        with self.assertRaises(TypeError):
            resolve_record(None, self.head, 'api.pay.mo', 'A', send=lambda *_: self.response(packet),
                allowed_origins=['https://first.yns.test'], ns_cache=NS(), watermarks=self.store,
                time_low=111, time_high=111, collect_signed=False)

    def test_only_policy_bound_product_entry_is_available(self):
        client = self.client(lambda *_: self.response(self.packet(2)))
        self.assertFalse(hasattr(client, 'resolve_online'))
        with self.assertRaises(TypeError):
            client.resolve({'name': 'api.pay.mo', 'kind': 'A'}, authority=self.head,
                           time_low=111, time_high=111)

    def test_real_brc24_multi_source_selects_highest(self):
        packets = [self.packet(1), self.packet(2, root='dd'*32, value='192.0.2.2')]
        def send(origin, question):
            self.assertEqual(question['query']['operation'], 'record')
            return self.response(packets[origin.startswith('https://second')])
        got = self.client(send).resolve({'name': 'api.pay.mo', 'kind': 'A', 'compare_sources': True},
                                               authority=self.head)
        self.assertEqual((got['sequence'], got['value']), (2, '192.0.2.2'))
        self.assertEqual(self.store.lookup(self.candidate(2).scope).sequence, 2)

    def test_same_sequence_conflict_not_selected(self):
        packets = [self.packet(2), self.packet(2, root='dd'*32)]
        def send(origin, question):
            return self.response(packets[origin.startswith('https://second')])
        got = self.client(send).resolve({'name': 'api.pay.mo', 'kind': 'A', 'compare_sources': True},
                                               authority=self.head)
        self.assertEqual(got['status'], 'conflict')
        self.assertTrue(self.store.lookup(self.candidate(2).scope).conflicted)

    def test_slow_second_source_never_extends_ttl(self):
        packet = self.packet(2)
        def send(origin, question):
            if origin.startswith('https://second'):
                self.tick += 9.6; self.utc += 9.6
            return self.response(packet)
        got = self.client(send).resolve({'name': 'api.pay.mo', 'kind': 'A', 'compare_sources': True},
                                               authority=self.head)
        self.assertEqual(got['ttl'], 0)

    def test_view_switch_during_real_fetch_never_writes(self):
        packet = self.packet(2)
        before, after = Barrier(2, timeout=5), Barrier(2, timeout=5)
        def send(origin, question):
            before.wait(); after.wait()
            return self.response(packet)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.client(send).resolve, {'name': 'api.pay.mo', 'kind': 'A'},
                                 authority=self.head)
            before.wait()
            self.policy.approve(ViewBinding(**(vars(self.binding) | {'target': 'ee'*32})))
            after.wait()
            with self.assertRaises(OnlinePolicyError): future.result(timeout=5)
        self.assertIsNone(self.store.lookup(self.candidate(2).scope))

    def test_expired_highest_never_falls_back(self):
        packets = [self.packet(1), self.packet(2, root='dd'*32, not_after=112)]
        def send(origin, question):
            if origin.startswith('https://second'):
                self.tick += 2; self.utc += 2
            return self.response(packets[origin.startswith('https://second')])
        with self.assertRaises(OnlinePolicyError):
            self.client(send).resolve({'name': 'api.pay.mo', 'kind': 'A', 'compare_sources': True},
                                             authority=self.head)
        self.assertIsNone(self.store.lookup(self.candidate(2).scope))
        # The transient S2 was never admitted; a later S1-only lookup can
        # succeed. This records the present anti-rollback boundary explicitly.
        later = self.client(lambda *_: self.response(packets[0])).resolve(
            {'name': 'api.pay.mo', 'kind': 'A'}, authority=self.head)
        self.assertEqual((later['status'], later['sequence']), ('record', 1))

    def test_expired_conflicting_offer_is_not_persistently_quarantined(self):
        offers = [self.packet(2), self.packet(2, root='dd'*32, not_after=112)]
        def send(origin, question):
            if origin.startswith('https://second'):
                self.tick += 2; self.utc += 2
            return self.response(offers[origin.startswith('https://second')])
        with self.assertRaises(OnlinePolicyError):
            self.client(send).resolve({'name': 'api.pay.mo', 'kind': 'A', 'compare_sources': True},
                                             authority=self.head)
        self.assertIsNone(self.store.lookup(self.candidate(2).scope))
        later = self.client(lambda *_: self.response(offers[0])).resolve(
            {'name': 'api.pay.mo', 'kind': 'A'}, authority=self.head)
        self.assertEqual((later['status'], later['sequence']), ('record', 2))

    def test_chain_config_bootstrap_uses_approved_view(self):
        packet = self.packet(2)
        config = {'chain': self.head.chain, 'root_outpoint': self.head.context['namespace_root'],
                  'rules': self.head.rules, 'view': {'target': self.head.target, 'height': self.head.height}}
        def bootstrap(chain, domain, send, origin, cache):
            self.assertEqual(chain, config)
            return self.head, {}, 1, DiscoveryResult((), origin)
        with patch('bsv_mosaic_yns_client._fixed_slot_route', side_effect=bootstrap):
            got = self.client(lambda *_: self.response(packet)).resolve(
                {'name': 'api.pay.mo', 'kind': 'A'}, chain_config=config)
        self.assertEqual((got['status'], got['sequence']), ('record', 2))

    def test_view_switch_after_commit_never_publishes(self):
        import bsv_mosaic_yns_client as module
        packet = self.packet(2)
        before, after = Barrier(2, timeout=5), Barrier(2, timeout=5)
        real_admit = module.admit_candidates
        def pause(*args, **kwargs):
            result = real_admit(*args, **kwargs)
            before.wait(); after.wait()
            return result
        with patch.object(module, 'admit_candidates', side_effect=pause):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(self.client(lambda *_: self.response(packet)).resolve,
                    {'name': 'api.pay.mo', 'kind': 'A'}, authority=self.head)
                before.wait()
                self.policy.approve(ViewBinding(**(vars(self.binding) | {'target': 'ee'*32})))
                after.wait()
                with self.assertRaises(OnlinePolicyError): future.result(timeout=5)
        self.assertEqual(self.store.lookup(self.candidate(2).scope).sequence, 2)

    def test_default_skips_old_source_and_uses_second(self):
        packets = [self.packet(1), self.packet(2, root='dd'*32)]
        # Seed the real watermark with the second, newer authenticated snapshot.
        from bsv_online_admission import admit_one
        newest = self.candidate(2, root='dd'*32)
        ticket, _ = self.policy.begin(self.binding)
        self.assertEqual(admit_one(self.policy, self.store, ticket, newest), 'accepted')
        visits = []
        def send(origin, question):
            visits.append(origin)
            return self.response(packets[origin.startswith('https://second')])
        got = self.client(send).resolve({'name': 'api.pay.mo', 'kind': 'A'},
                                               authority=self.head)
        self.assertEqual((got['status'], got['sequence']), ('record', 2))
        self.assertEqual(len(visits), 2)

    def test_newer_commit_between_admission_and_result_refuses_old_answer(self):
        import bsv_mosaic_yns_client as module
        older, newer = self.packet(2), self.packet(3, root='dd'*32)
        before, after = Barrier(2, timeout=5), Barrier(2, timeout=5)
        real_admit = module.admit_candidates
        def pause(policy, watermarks, ticket, candidates, **kwargs):
            result = real_admit(policy, watermarks, ticket, candidates, **kwargs)
            if candidates[0].sequence == 2:
                before.wait(); after.wait()
            return result
        with patch.object(module, 'admit_candidates', side_effect=pause):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(self.client(lambda *_: self.response(older)).resolve,
                    {'name': 'api.pay.mo', 'kind': 'A'}, authority=self.head)
                before.wait()
                newer_result = self.client(lambda *_: self.response(newer)).resolve(
                    {'name': 'api.pay.mo', 'kind': 'A'}, authority=self.head)
                self.assertEqual(newer_result['sequence'], 3)
                after.wait()
                with self.assertRaises(OnlinePolicyError): future.result(timeout=5)

    def test_concurrent_advance_retries_other_sources_once(self):
        import bsv_mosaic_yns_client as module
        older, newer = self.packet(1), self.packet(2, root='dd'*32)
        before, after = Barrier(2, timeout=5), Barrier(2, timeout=5)
        real_admit = module.admit_candidates
        paused = False
        def pause(policy, watermarks, ticket, candidates, **kwargs):
            nonlocal paused
            if candidates[0].sequence == 1 and not paused:
                paused = True
                before.wait(); after.wait()
            return real_admit(policy, watermarks, ticket, candidates, **kwargs)
        def send(origin, question):
            return self.response(newer if origin.startswith('https://second') else older)
        with patch.object(module, 'admit_candidates', side_effect=pause):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(self.client(send).resolve,
                    {'name': 'api.pay.mo', 'kind': 'A'}, authority=self.head)
                before.wait()
                newer_result = self.client(lambda *_: self.response(newer)).resolve(
                    {'name': 'api.pay.mo', 'kind': 'A'}, authority=self.head)
                self.assertEqual(newer_result['sequence'], 2)
                after.wait()
                self.assertEqual(future.result(timeout=5)['sequence'], 2)


if __name__ == '__main__': unittest.main()
