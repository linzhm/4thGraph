"""Check role adapter boundaries independently of the evidence verifier."""
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
from socket import SHUT_WR
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'fourthgraph/namespace'))
import role_demo_backend as demo


class RoleDemoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = {'schema': demo.SCHEMA, 'chain_config': {'manifest': '/test/manifest',
            'manifest_sha256': 'a' * 64, 'view': {'target': 'b' * 64, 'height': 100},
            'root_outpoint': {'txid': 'c' * 64, 'vout': 0}, 'chain': 'd' * 64, 'rules': 'e' * 64},
            'providers': {'https://one.example': 'http://127.0.0.1:17777',
                          'https://two.example': 'http://127.0.0.1:17778'},
            'time_low': 1000, 'time_high': 1001, 'name': 'api.pay.mo', 'kind': 'A',
            'watermark_dir': self.tmp.name}

    def load(self, config=None, digest=None):
        path = Path(self.tmp.name) / 'config.json'
        body = json.dumps(config or self.config).encode()
        path.write_bytes(body)
        return demo.load_config(path, digest or sha256(body).hexdigest())

    def test_config_pins_scope_and_loopback(self):
        self.assertEqual(self.load(), self.config)
        with self.assertRaises(ValueError): self.load(digest='0' * 64)
        for providers in ({'https://one.example': 'http://localhost:17777'},
                          {'https://one.example': 'http://127.0.0.1:17777', 'https://two.example': 'http://127.0.0.1:17777'}):
            with self.subTest(providers=providers), self.assertRaises(ValueError):
                self.load(self.config | {'providers': providers})
        with self.assertRaises(ValueError): self.load(self.config | {'name': 'api.other.mo'})

    def test_roles_report_verifier_result_and_fail_closed(self):
        instance = demo.RoleDemo(self.load())
        head = SimpleNamespace(context={'namespace_root': self.config['chain_config']['root_outpoint']},
            target='b' * 64, height=100, domain='pay.mo', control_outpoint='d:0', owner_hash160='e' * 40,
            zone_root='f' * 64, effective_expiry_height=110, policy_value=None)
        with patch.object(instance, '_authority', return_value=(head, None, 1123)):
            root = instance.apply({'role': 'root', 'action': 'verify'})
            self.assertEqual(root['root_outpoint'], self.config['chain_config']['root_outpoint'])
            holder = instance.apply({'role': 'holder', 'action': 'inspect'})
            self.assertEqual((holder['control_outpoint'], holder['zone_mode']), ('d:0', 'onchain'))
        with patch.object(instance, '_authority', side_effect=ValueError('bad proof')):
            self.assertEqual(instance.apply({'role': 'root', 'action': 'verify'})['status'], 'evidence_unavailable')
        with self.assertRaises(ValueError):
            instance.apply({'role': 'visitor', 'action': 'resolve', 'name': 'api.other.mo'})
        with self.assertRaises(ValueError):
            instance.apply({'role': 'holder', 'action': 'update'})
        with self.assertRaises(ValueError):
            instance.apply({'role': 'server', 'action': 'inspect', 'provider': 'https://unknown.example'})

    def test_visitor_uses_fixed_chain_and_host_time(self):
        instance = demo.RoleDemo(self.load())
        with patch.object(instance.client, 'resolve', return_value={'status': 'record', 'value': '192.0.2.1'}) as resolve:
            answer = instance.apply({'role': 'visitor', 'action': 'resolve', 'compare_sources': True})
            self.assertEqual(answer['value'], '192.0.2.1')
            self.assertEqual(resolve.call_args.kwargs, {'chain_config': self.config['chain_config']})
        with self.assertRaises(ValueError):
            instance.apply({'role': 'visitor', 'action': 'resolve', 'time_low': 0})

    def test_server_reuses_its_verified_authority_and_index_for_one_origin(self):
        instance = demo.RoleDemo(self.load())
        head = object()
        route_cache = object()
        inner = SimpleNamespace(resolve=lambda *args, **kwargs: {'status': 'record'})
        with patch('role_demo_backend.NSCache', return_value=route_cache), \
             patch.object(instance, '_authority', return_value=(head, {}, 123)) as bootstrap, \
             patch('role_demo_backend.YnsClient', return_value=inner) as client, \
             patch.object(inner, 'resolve', wraps=inner.resolve) as resolve:
            result = instance.apply({'role': 'server', 'action': 'inspect', 'provider': 'https://one.example'})
        self.assertEqual(result['status'], 'verified')
        bootstrap.assert_called_once_with('https://one.example', ns_cache=route_cache)
        self.assertEqual(client.call_args.kwargs['allowed_origins'], ['https://one.example'])
        self.assertIs(client.call_args.kwargs['ns_cache'], route_cache)
        self.assertIs(resolve.call_args.kwargs['authority'], head)
        self.assertNotIn('chain_config', resolve.call_args.kwargs)

    def test_updates_require_explicit_injection_and_exact_request_shape(self):
        read_only = demo.RoleDemo(self.load())
        with self.assertRaises(ValueError):
            read_only.apply({'role': 'holder', 'action': 'preview', 'value': '192.0.2.2'})
        updater = SimpleNamespace(preview=lambda value: {'status': 'preview', 'value': value},
                                  confirm=lambda publication_id: {'status': 'published', 'id': publication_id},
                                  reconcile=lambda: {'status': 'accepted'},
                                  list_operations=lambda **kw: {'status': 'ok', **kw},
                                  inspect_operation=lambda publication_id: {'status': 'operation', 'id': publication_id},
                                  cancel=lambda publication_id: {'status': 'abandoned', 'id': publication_id})
        instance = demo.RoleDemo(self.load(), updater=updater)
        self.assertEqual(instance.state()['capabilities']['holder'],
                         ['inspect', 'preview', 'confirm', 'reconcile', 'operations', 'inspect_operation', 'cancel'])
        self.assertEqual(instance.apply({'role': 'holder', 'action': 'preview', 'value': '192.0.2.2'})['status'], 'preview')
        self.assertEqual(instance.apply({'role': 'holder', 'action': 'confirm', 'publication_id': 'id'})['id'], 'id')
        self.assertEqual(instance.apply({'role': 'holder', 'action': 'reconcile'})['status'], 'accepted')
        self.assertEqual(instance.apply({'role': 'holder', 'action': 'operations'})['limit'], 20)
        self.assertEqual(instance.apply({'role': 'holder', 'action': 'inspect_operation', 'publication_id': 'id'})['id'], 'id')
        self.assertEqual(instance.apply({'role': 'holder', 'action': 'cancel', 'publication_id': 'id'})['status'], 'abandoned')
        with self.assertRaises(ValueError):
            instance.apply({'role': 'holder', 'action': 'confirm', 'publication_id': 'id', 'path': '/tmp/key'})
        with self.assertRaises(ValueError):
            instance.apply({'role': 'holder', 'action': 'operations', 'scope': 'other'})

    def test_http_requires_same_origin(self):
        instance = demo.RoleDemo(self.load())
        server = demo.serve(instance, 0)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f'http://127.0.0.1:{server.server_port}'
        with urlopen(base + '/api/state') as reply:
            self.assertEqual(json.load(reply)['mode'], 'local_fixed_slot_regtest')
        body = b'{"role":"holder","action":"update"}'
        for origin, expected in [('https://evil.example', 403), (base, 400)]:
            request = Request(base + '/api/action', data=body, headers={'Content-Type': 'application/json', 'Origin': origin})
            with self.assertRaises(HTTPError) as error: urlopen(request)
            self.assertEqual(error.exception.code, expected)
        def stale(_value):
            raise demo.PreviewStale('source changed')
        instance.updater = SimpleNamespace(preview=stale)
        request = Request(base + '/api/action', data=b'{"role":"holder","action":"preview","value":"192.0.2.2"}',
                          headers={'Content-Type': 'application/json', 'Origin': base})
        with self.assertRaises(HTTPError) as error:
            urlopen(request)
        self.assertEqual(error.exception.code, 409)
        self.assertEqual(json.load(error.exception)['status'], 'preview_stale')

        with patch.object(instance, 'apply') as apply:
            connection = HTTPConnection('127.0.0.1', server.server_port, timeout=3)
            try:
                connection.request('POST', '/api/action', body, {
                    'Content-Type': 'application/json', 'Content-Length': str(len(body) + 1), 'Origin': base,
                })
                connection.sock.shutdown(SHUT_WR)
                with connection.getresponse() as response:
                    self.assertEqual(response.status, 400)
                    self.assertEqual(json.load(response)['error'], 'incomplete request body')
            finally:
                connection.close()
            apply.assert_not_called()


if __name__ == '__main__': unittest.main()
