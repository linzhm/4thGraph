"""Actual signer/store and authorization; SMT and authenticated transport are fixtures."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
from threading import Barrier, Thread
import unittest
from unittest.mock import patch

import test_zone_supersession as fixture
from bsv_supersession_observer import SupersessionObserver
from yns_zone_outbox import ZoneOutbox


class Session:
    def __init__(self, test, actual='source', authenticated=True, mutate=None):
        self.test, self.actual, self.authenticated, self.mutate = test, actual, authenticated, mutate
        self.calls = []
    def __enter__(self): return self
    def __exit__(self, *_): return False
    def send(self, origin, question):
        answer = self.test.send(self.actual, question)
        self.calls.append((origin, deepcopy(question), deepcopy(answer)))
        return self.mutate(question, answer) if self.mutate else answer
    def attest(self, origin, reference, raw):
        if not self.authenticated or origin != self.actual or len(self.calls) != 2:
            raise ValueError('unauthenticated target')
        inv, get = self.calls
        if (inv[0] != origin or get[0] != origin or inv[1]['query']['operation'] != 'inventory'
                or get[1]['query']['operation'] != 'archive'
                or inv[2]['outputs'][0]['context']['reference'] != reference
                or get[1]['query']['digest'] != sha256(raw).hexdigest()
                or get[1]['query']['size'] != len(raw)):
            raise ValueError('invalid authenticated transcript')
        return {'transport': 'controlled-test-fixture'}


class ObserverTests(unittest.TestCase):
    setUp = fixture.SupersessionTests.setUp
    backend = fixture.SupersessionTests.backend
    send = fixture.SupersessionTests.send
    make_updater = fixture.SupersessionTests.make_updater
    other_archive = fixture.SupersessionTests.other_archive
    prepare_originals = fixture.SupersessionTests.prepare_originals

    def observer(self, *, session=None, utc=lambda: (111, 112), factories=None, authority=None):
        return SupersessionObserver(outbox=self.outbox, authority=authority or self.head,
            authorization=self.auth, wasm=self.wasm, utc=utc,
            factories=factories if factories is not None else {'source': lambda: session or Session(self)})

    def add_new(self, destination='source'):
        archive = self.other_archive('192.0.2.99')
        self.assertEqual(self.origin[destination].run('import', {'archive': archive})['status'], 'accepted')
        return archive

    def test_observe_external_archive_and_response_loss_recovery(self):
        a, b = self.prepare_originals()
        self.add_new()
        obs = self.observer()
        result = obs.observe(a)
        self.assertEqual(result['status'], 'observed')
        self.assertEqual(result['observation']['reference']['sequence'], 4)
        self.assertGreater(result['inventory_bytes'] + result['archive_bytes'], 0)
        # Simulate restart/response loss. No online service is needed to read history.
        self.outbox = ZoneOutbox(self.work/'outbox.db')
        result = self.observer(factories={'source': lambda: self.fail('network used')}).observe(a)
        self.assertEqual((result['status'], result['verification']), ('historical_observation', 'integrity_only'))
        self.assertEqual(self.observer().observe(b)['status'], 'observed')
        with sqlite3.connect(self.work/'outbox.db') as db:
            self.assertEqual(db.execute('SELECT count(*) FROM supersession_objects').fetchone()[0], 1)

    def test_authentication_and_approved_destination_enforced(self):
        a, _ = self.prepare_originals(); self.add_new()
        for session in (Session(self, authenticated=False), Session(self, actual='mirror')):
            with self.subTest(session=session), self.assertRaises(ValueError): self.observer(session=session).observe(a)
        with self.assertRaisesRegex(ValueError, 'not approved'):
            self.observer(factories={'mirror': lambda: Session(self, actual='mirror')}).observe(a)
        self.assertIsNone(self.outbox.read_supersession(self.updater.scope, a, 'source'))

    def test_mirror_alone_newer_and_source_missing_do_not_mark(self):
        a, _ = self.prepare_originals(); self.add_new('mirror')
        with self.assertRaises(ValueError): self.observer().observe(a)
        self.origin.pop('source')
        with self.assertRaises(KeyError): self.observer().observe(a)
        self.assertIsNone(self.outbox.read_supersession(self.updater.scope, a, 'source'))

    def test_wrong_view_scope_and_corrupt_archive_rejected(self):
        a, _ = self.prepare_originals(); self.add_new()
        def mutate_field(field, value):
            def mutate(q, reply):
                if q['query']['operation'] == 'inventory':
                    reply['outputs'][0]['context']['reference'][field] = value
                return reply
            return mutate
        for field, value in [('target', 'ff'*32), ('height', 115), ('scope', 'ff'*32)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.observer(session=Session(self, mutate=mutate_field(field, value))).observe(a)
        def corrupt(q, reply):
            if q['query']['operation'] == 'archive': reply['outputs'][0]['context']['archive'] = 'eA=='
            return reply
        with self.assertRaises(ValueError): self.observer(session=Session(self, mutate=corrupt)).observe(a)
        self.assertIsNone(self.outbox.read_supersession(self.updater.scope, a, 'source'))

    def test_current_time_expired_and_same_sequence_rejected(self):
        a, _ = self.prepare_originals(); self.add_new()
        with self.assertRaises(ValueError): self.observer(utc=lambda: (131, 131)).observe(a)
        raw = self.outbox.read_archive(self.updater.scope, a)
        from base64 import b64encode
        old = self.backend('older_source')
        self.assertEqual(old.run('import', {'archive': b64encode(raw).decode()})['status'], 'accepted')
        self.origin['source'] = old
        with self.assertRaisesRegex(ValueError, 'strictly greater'):
            self.observer().observe(a)
        self.assertIsNone(self.outbox.read_supersession(self.updater.scope, a, 'source'))

    def test_historical_a_expired_b_valid_and_rollback_does_not_erase_observation(self):
        a, _ = self.prepare_originals(); self.add_new()
        # Existing A expires at 130. Current B here expires too, so mint valid B for later.
        other = self.other_archive('192.0.2.100', publication_id='aa'*16)
        from yns_offchain_wire import sign_snapshot
        other['snapshot'] = sign_snapshot(self.auth, zone_root=fixture.fixtures.root(other['records']),
                                           sequence=5, not_before=129, not_after=150, ttl=10, agent_key=self.agent)
        self.source.time = {'time_low': 131, 'time_high': 131}
        self.assertEqual(self.source.run('import', {'archive': other})['status'], 'accepted')
        obs = self.observer(utc=lambda: (131, 131))
        self.assertEqual(obs.observe(a)['status'], 'observed')
        self.origin['source'] = self.mirror  # Source restored to its earlier S1 database.
        self.assertEqual(obs.observe(a)['status'], 'historical_observation')

    def test_missing_archive_and_forged_signature_fail(self):
        a, _ = self.prepare_originals(); self.add_new()
        def missing(question, reply):
            if question['query']['operation'] == 'archive':
                del reply['outputs'][0]['context']['archive']
            return reply
        with self.assertRaises(KeyError): self.observer(session=Session(self, mutate=missing)).observe(a)
        from base64 import b64encode
        ref, raw, archive, _ = self.updater._read('source')
        archive['snapshot']['signature'] = '00' * 64
        raw = json.dumps(archive, sort_keys=True, separators=(',', ':')).encode()
        class Forged(Session):
            def send(inner, origin, question):
                if question['query']['operation'] == 'inventory':
                    answer = self.send(origin, question)
                    reference = answer['outputs'][0]['context']['reference']
                    reference['object_digest'], reference['size'] = sha256(raw).hexdigest(), len(raw)
                else:
                    answer = {'outputs': [{'txid': self.context['outpoint']['txid'], 'outputIndex': 0,
                               'context': {'archive': b64encode(raw).decode()}}], 'responseBytes': len(raw)}
                inner.calls.append((origin, deepcopy(question), deepcopy(answer)))
                return answer
        with self.assertRaises(ValueError): self.observer(session=Forged(self)).observe(a)
        self.assertIsNone(self.outbox.read_supersession(self.updater.scope, a, 'source'))

    def test_commit_then_lost_response_reads_history(self):
        a, _ = self.prepare_originals(); self.add_new()
        original = self.outbox.observe_supersession
        def lose_response(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError('response lost after commit')
        with patch.object(self.outbox, 'observe_supersession', side_effect=lose_response):
            with self.assertRaisesRegex(OSError, 'response lost'):
                self.observer().observe(a)
        self.outbox = ZoneOutbox(self.work/'outbox.db')
        self.assertEqual(self.observer().observe(a)['status'], 'historical_observation')

    def test_concurrent_same_archive_returns_the_committed_observation(self):
        a, _ = self.prepare_originals(); self.add_new()
        barrier = Barrier(2, timeout=10)
        original = self.outbox.observe_supersession
        def synchronized(*args, **kwargs):
            barrier.wait()
            return original(*args, **kwargs)
        class Labelled(Session):
            def __init__(inner, label):
                super().__init__(self)
                inner.label = label
            def attest(inner, *args):
                return super().attest(*args) | {'label': inner.label}
        left = self.observer(session=Labelled('left'), utc=lambda: (111, 112))
        right = self.observer(session=Labelled('right'), utc=lambda: (111, 113))
        with patch.object(self.outbox, 'observe_supersession', side_effect=synchronized):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(observer.observe, a) for observer in (left, right)]
                results = [future.result(timeout=20) for future in futures]
        self.assertEqual({row['status'] for row in results}, {'observed', 'historical_observation'})
        stored = self.outbox.read_supersession(self.updater.scope, a, 'source')['observation']
        self.assertTrue(all(row['observation'] == stored for row in results))
        history = next(row for row in results if row['status'] == 'historical_observation')
        self.assertEqual(history['verification'], 'integrity_only')

    def test_archive_over_overlay_limit_rejected_before_fetch(self):
        a, _ = self.prepare_originals(); self.add_new()
        def oversized(question, reply):
            if question['query']['operation'] == 'inventory':
                reply['outputs'][0]['context']['reference']['size'] = 700 * 1024 + 1
            return reply
        session = Session(self, mutate=oversized)
        with self.assertRaisesRegex(ValueError, 'overlay limit'):
            self.observer(session=session).observe(a)
        self.assertEqual(len(session.calls), 1)
        self.assertIsNone(self.outbox.read_supersession(self.updater.scope, a, 'source'))

    def test_host_http_session_caps_response_before_json_decode(self):
        a, b = self.prepare_originals(); self.add_new()
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(inner):
                question = json.loads(inner.rfile.read(int(inner.headers['Content-Length'])))
                data = json.dumps(owner.send('source', question)).encode()
                if question['query']['operation'] == 'archive' and inner.path == '/oversized':
                    data = b' ' * (1024 * 1024 + 1)
                inner.send_response(200)
                inner.send_header('Content-Length', str(len(data)))
                inner.end_headers()
                try: inner.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError): pass
            def log_message(inner, *_args): pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        class BoundedLocalSession(Session):
            def __init__(inner, path):
                super().__init__(owner)
                inner.path = path
            def send(inner, origin, question):
                conn = HTTPConnection('127.0.0.1', server.server_port, timeout=2)
                try:
                    conn.request('POST', inner.path, json.dumps(question), {'Content-Type': 'application/json'})
                    response = conn.getresponse()
                    raw = response.read(1024 * 1024 + 1)
                    if len(raw) > 1024 * 1024:
                        raise ValueError('bounded transport rejected oversized response')
                    result = json.loads(raw)
                    inner.calls.append((origin, deepcopy(question), deepcopy(result)))
                    return result
                finally:
                    conn.close()
        self.assertEqual(self.observer(session=BoundedLocalSession('/valid')).observe(a)['status'], 'observed')
        with self.assertRaisesRegex(ValueError, 'bounded transport'):
            self.observer(session=BoundedLocalSession('/oversized')).observe(b)
        self.assertIsNone(self.outbox.read_supersession(self.updater.scope, b, 'source'))


if __name__ == '__main__': unittest.main()
