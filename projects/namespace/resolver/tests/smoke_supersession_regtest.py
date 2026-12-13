#!/usr/bin/env python3
"""Exercise supersession with an isolated BSV node and three local Overlays.

Uses public regtest keys and intentionally mutates/restarts only its temporary
fixture. The loopback transcript is a host-trusted local observation, not a
remote cryptographic receipt. Requires Apple Container and pinned dependencies.
"""
from argparse import ArgumentParser
from base64 import b64decode
from contextlib import ExitStack, closing
from copy import deepcopy
from hashlib import sha256
import json
import multiprocessing
import os
from pathlib import Path
from queue import Empty
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from urllib.parse import urlsplit

if not __debug__:
    raise RuntimeError('this smoke requires assertions; do not use Python optimization')
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'fourthgraph/namespace'), str(ROOT / 'python'), str(ROOT / 'fourthgraph/paired_auction')]
from bsv_offchain_resolution import check_archive
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_overlay_client import _call, loopback_lookup
from bsv_supersession_observer import SupersessionObserver
from bsv_zone_io import wasm_state
from role_demo_regtest import (DemoStopped, NAMESPACE_ENV, NOW, ORIGINS, _host, _key, _policy,
                               _provider_config, _publish_snapshot, _stop, _submit)
from role_demo_update import CONTRACT, DemoZoneUpdater
from yns_offchain_signer import SnapshotSigner
from yns_zone_outbox import ZoneOutbox
from zone_regtest import CHILD_BIDDER_SCALAR, run


_stop_requested = False


class StopRequested(Exception):
    """A cooperative SIGTERM, raised only after resource cleanup is registered."""


def request_stop(_signum, _frame):
    global _stop_requested
    _stop_requested = True


def checkpoint():
    if _stop_requested:
        raise StopRequested()


def stop_history_child(process, *, timeout=5):
    """Terminate, then kill a stubborn child, and confirm it was reaped."""
    if process.is_alive():
        process.terminate()
        process.join(timeout)
    if process.is_alive():
        process.kill()
        process.join(timeout)
    if process.is_alive():
        raise RuntimeError('historical observer child could not be reaped')


class LocalSession:
    """Controlled host mapping; not authenticated transport to a remote peer."""
    def __init__(self, origin, hosts, *, deny=False):
        self.origin, self.hosts, self.deny = origin, hosts, deny
        self.calls = []

    def __enter__(self): return self
    def __exit__(self, *_): return False

    def _check_listener(self):
        checkpoint()
        process, endpoint, config_path, config_pin = self.hosts[self.origin]
        parts = urlsplit(endpoint)
        if (parts.scheme != 'http' or parts.hostname != '127.0.0.1' or not parts.port
                or parts.path or parts.query or parts.fragment or process.poll() is not None
                or sha256(config_path.read_bytes()).hexdigest() != config_pin):
            raise OSError('approved local listener is unavailable or its fixture changed')
        output = subprocess.check_output(['lsof', '-nP', '-t', f'-iTCP:{parts.port}', '-sTCP:LISTEN'], text=True)
        if output.splitlines() != [str(process.pid)]:
            raise OSError('local listener no longer belongs to the fixture process')
        return endpoint

    def send(self, origin, question):
        if origin != self.origin or len(self.calls) >= 2:
            raise ValueError('unapproved origin or extra lookup')
        expected = ('inventory', 'archive')[len(self.calls)]
        if question['query'].get('operation') != expected:
            raise ValueError('unexpected BRC-24 operation order')
        endpoint = self._check_listener()
        start = monotonic()
        reply = loopback_lookup(endpoint, question)
        elapsed = monotonic() - start
        self._check_listener()
        self.calls.append((deepcopy(question), deepcopy(reply), elapsed))
        return reply

    def attest(self, origin, reference, raw):
        if self.deny or origin != self.origin or len(self.calls) != 2:
            raise ValueError('host loopback authentication unavailable')
        endpoint = self._check_listener()
        inventory, archive = self.calls
        inv_context = inventory[1]['outputs'][0]['context']
        arc_context = archive[1]['outputs'][0]['context']
        query = archive[0]['query']
        if (inv_context['reference'] != reference or query['digest'] != reference['object_digest']
                or query['size'] != reference['size'] or b64decode(arc_context['archive'], validate=True) != raw
                or sha256(raw).hexdigest() != reference['object_digest'] or len(raw) != reference['size']):
            raise ValueError('host transcript does not bind the exact archive and inventory')
        return {'transport': 'controlled-local-loopback', 'origin': origin, 'endpoint': endpoint,
                'listener_pid': self.hosts[origin][0].pid, 'config_sha256': self.hosts[origin][3]}


def no_network():
    raise RuntimeError('historical read must not contact a service')


def read_history_child(outbox_path, authority, authorization, wasm, origin, publication_id, output):
    try:
        observer = SupersessionObserver(outbox=ZoneOutbox(outbox_path), authority=authority,
            authorization=authorization, wasm=wasm, utc=lambda: (1004, 1004), factories={origin: no_network})
        answer = observer.observe(publication_id)
        output.put(('ok', answer['status'], answer['verification']))
    except BaseException as error:
        output.put(('error', type(error).__name__, str(error)))


def restart_host(stack, hosts, origin):
    process, endpoint, config, pin = hosts[origin]
    _stop(process)
    restarted = subprocess.Popen(process.args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 env=dict(os.environ, YNS_OVERLAY_REPLICA_ORIGIN=ORIGINS[2]))
    stack.callback(_stop, restarted)
    checkpoint()
    deadline = monotonic() + 30
    port = urlsplit(endpoint).port
    while monotonic() < deadline and restarted.poll() is None:
        checkpoint()
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=0.2):
                hosts[origin] = (restarted, endpoint, config, pin)
                return
        except OSError:
            sleep(0.1)
    raise RuntimeError('local Overlay did not restart')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--fourthgraph', type=Path, required=True)
    parser.add_argument('--native', type=Path, required=True)
    parser.add_argument('--zone-manifest', type=Path, required=True)
    parser.add_argument('--zone-manifest-sha256', required=True)
    parser.add_argument('--online-resolution', action='store_true',
                        help='also exercise uncached guarded multi-source resolution')
    args = parser.parse_args()
    missing = [name for name in (*NAMESPACE_ENV, 'YNS_OVERLAY_PACKAGE_DIR') if not os.environ.get(name)]
    if missing: parser.error('missing environment: ' + ', '.join(missing))
    checkout, native, manifest = (path.resolve(strict=True) for path in (args.fourthgraph, args.native, args.zone_manifest))
    if sha256(manifest.read_bytes()).hexdigest() != args.zone_manifest_sha256:
        parser.error('Zone WASM manifest digest mismatch')
    wasm = SimpleNamespace(manifest=manifest, manifest_sha256=args.zone_manifest_sha256)
    owner, agent, successor = _key(CHILD_BIDDER_SCALAR), _key(35), _key(36)
    with TemporaryDirectory(prefix='yns-supersession-smoke-') as name, ExitStack() as stack:
        work = Path(name).resolve()
        node = work / 'node'
        node.mkdir()

        def observe(phase, snapshot, _observed_ns):
            checkpoint()
            if phase != 'before_child_transfer': raise RuntimeError('unexpected fixture phase')
            base = _provider_config(snapshot, checkout, wasm)
            hosts, services = {}, {}
            for index, origin in enumerate(ORIGINS):
                checkpoint()
                directory = work / f'provider-{index}'
                config = base | {'store': 'provider.sqlite'}
                process, endpoint = _host(stack, directory, config)
                checkpoint()
                service = SignedOverlayBackend(config, directory)
                _submit(endpoint, config['route']['child']['beef'], service.authority.context['outpoint']['vout'])
                path = directory / 'provider.json'
                hosts[origin] = (process, endpoint, path, sha256(path.read_bytes()).hexdigest())
                services[origin] = service
            print('fixture:', json.dumps({'directory': str(work),
                  'overlays': {origin: {'pid': process.pid, 'endpoint': endpoint}
                               for origin, (process, endpoint, _, _) in hosts.items()}}), flush=True)
            checkpoint()
            _publish_snapshot(work, wasm, list(services.values()), owner, agent)
            checkpoint()
            source_origin, mirror_origin = ORIGINS[1], ORIGINS[2]
            source, mirror = services[source_origin], services[mirror_origin]
            head = source.authority
            assert all(service.authority == head for service in services.values())
            initial = source._current()
            assert initial is not None and initial[0].sequence == 1
            baseline, _, original_zone, _ = initial
            backup = work / 'source-s1.sqlite'
            with closing(sqlite3.connect(source.store_path)) as live, closing(sqlite3.connect(backup)) as copy:
                live.backup(copy)
            signer = SnapshotSigner(work / 'publisher.sqlite')
            outbox = ZoneOutbox.create(work / 'outbox.sqlite')
            def send(origin, question): return loopback_lookup(hosts[origin][1], question)
            updater = DemoZoneUpdater(source=source, mirror=mirror, source_origin=source_origin,
                mirror_origin=mirror_origin, send=send, wasm=wasm, signer=signer, outbox=outbox,
                lock_path=work / 'update.lock', agent_key=agent, authorization=original_zone['authorization'], **NOW)
            preview = updater.preview('192.0.2.58')
            operation_id = preview['publication_id']
            staged = updater.previews[operation_id]
            outbox.enqueue(updater.scope, operation_id, staged['intent'], [source_origin],
                           authorize=updater._authorize, baseline=staged['baseline'] | {'source': source_origin})
            raw_a = outbox.prepare(updater.scope, operation_id, signer_contract=CONTRACT,
                                    authorize=updater._authorize, sign=updater._sign, verify=updater._verify)
            signed_a = json.loads(raw_a)
            checked_a = check_archive(wasm, head, **signed_a, **NOW)
            assert checked_a['sequence'] == 2
            assert not outbox.operation(updater.scope, operation_id)['destinations'][0]['delivered']
            assert source.run('inventory', {})['reference']['sequence'] == 1
            records = deepcopy(signed_a['records'])
            next(row for row in records if row['key'] == {'relative': 'api', 'kind': 'A'})['value'] = '192.0.2.59'
            root_b = wasm_state(wasm, 'zone_root', records=records)['zone']
            body = signed_a['snapshot']['body']
            snapshot_b = signer.prepare(head.policy_value, head.context, head.owner_hash160,
                signed_a['authorization'], publication_id='ab'*16, zone_root=root_b,
                not_before=body['not_before'], not_after=body['not_after'], ttl=body['ttl'], agent_key=agent,
                baseline={'scope': updater.scope, 'sequence': checked_a['sequence'],
                          'snapshot_digest': checked_a['snapshot_digest']}, **NOW)
            archive_b = {'authorization': signed_a['authorization'], 'snapshot': snapshot_b, 'records': records}
            checked_b = check_archive(wasm, head, **archive_b, **NOW)
            assert checked_b['sequence'] == 3
            print('A signed S2 and not delivered; independent B signed S3 with real signer and WASM', flush=True)
            checkpoint()
            sessions = []
            def factory(deny=False):
                session = LocalSession(source_origin, hosts, deny=deny)
                sessions.append(session)
                return session
            def observer(*, deny=False, factories=None):
                return SupersessionObserver(outbox=outbox, authority=head, authorization=signed_a['authorization'],
                    wasm=wasm, utc=lambda: (1004, 1004),
                    factories=factories if factories is not None else {source_origin: lambda: factory(deny)})
            def no_observation():
                assert outbox.read_supersession(updater.scope, operation_id, source_origin) is None

            # A newer mirror alone cannot stand in for the operation's original target.
            assert mirror.run('import', {'archive': archive_b})['status'] == 'accepted'
            mirror_inventory, _ = _call(send, mirror_origin, head, 'inventory')
            source_inventory, _ = _call(send, source_origin, head, 'inventory')
            assert (mirror_inventory['reference']['sequence'], source_inventory['reference']['sequence']) == (3, 1)
            if args.online_resolution:
                from bsv_mosaic_yns_client import YnsClient
                from bsv_online_admission import authority_binding
                from bsv_signed_zone_discovery import NSCache
                from yns_cache import CachePolicy
                from yns_offchain_watermark import SnapshotWatermarks
                from yns_online_policy import OnlinePolicy
                # Fixed clocks intentionally model the same simulated 1004 UTC
                # as the regtest signer; this is not wall-clock or selection proof.
                online = OnlinePolicy(clock=lambda: 0, utc=lambda: (1004, 1004),
                                      max_view_age=300, max_utc_width=1, clock_slack=0)
                online.approve(authority_binding(head))
                traffic = []
                def measured(origin, question):
                    response = send(origin, question)
                    traffic.append({'origin': origin, 'operation': question['query']['operation'],
                                    'request_bytes': response['requestBytes'],
                                    'response_bytes': response['responseBytes']})
                    return response
                client = YnsClient(wasm, send=measured, allowed_origins=ORIGINS, ns_cache=NSCache(),
                                   watermarks=SnapshotWatermarks(work / 'online-watermark.sqlite'),
                                   cache_policy=CachePolicy(30, 5, 30), online_policy=online)
                selected = client.resolve({'name': 'api.pay.mo', 'kind': 'A', 'compare_sources': True},
                                                 chain_config=base['chain_config'])
                assert (selected['status'], selected['sequence'], selected['value']) == ('record', 3, '192.0.2.59')
                assert 0 <= selected['ttl'] <= 30
                cold = list(traffic)
                assert [item['operation'] for item in cold].count('route') == 1
                assert [item['operation'] for item in cold].count('record') == 3
                traffic.clear()
                cached = client.resolve({'name': 'api.pay.mo', 'kind': 'A'},
                                               chain_config=base['chain_config'])
                assert (cached['sequence'], cached['ns_source'], traffic) == (3, 'cache', [])
                compared = client.resolve({'name': 'api.pay.mo', 'kind': 'A', 'compare_sources': True},
                                                 chain_config=base['chain_config'])
                compared_traffic = list(traffic)
                assert compared['sequence'] == 3
                assert [item['operation'] for item in compared_traffic].count('route') == 1
                assert [item['operation'] for item in compared_traffic].count('record') == 3
                traffic.clear()
                fallback = client.resolve({'name': 'api.pay.mo', 'kind': 'A', 'refresh': True},
                                                 chain_config=base['chain_config'])
                record_sources = [item['origin'] for item in traffic if item['operation'] == 'record']
                assert (fallback['sequence'], fallback['value']) == (3, '192.0.2.59')
                assert record_sources[-1] == mirror_origin and len(record_sources) >= 2
                print('online guarded cold/cache/compare/fallback:', json.dumps({'sequence': 3,
                      'cache_ttl': cached['ttl'], 'cold': cold, 'cache': [], 'compare': compared_traffic,
                      'fallback': traffic, 'clock': 'simulated fixed UTC and tick'}), flush=True)
                from role_demo_backend import RoleDemo
                role_traffic = []
                def role_transport(endpoint, question):
                    response = loopback_lookup(endpoint, question)
                    role_traffic.append({'endpoint': endpoint, 'operation': question['query']['operation'],
                                         'response_bytes': response['responseBytes']})
                    return response
                role_config = {'schema': 'yns.role-demo/1', 'chain_config': base['chain_config'],
                               'providers': {origin: hosts[origin][1] for origin in ORIGINS}, **NOW,
                               'name': 'api.pay.mo', 'kind': 'A', 'watermark_dir': str(work)}
                role = RoleDemo(role_config, transport=role_transport)
                inspected = role.apply({'role': 'server', 'action': 'inspect', 'provider': mirror_origin})
                assert (inspected['status'], inspected['answer']['sequence']) == ('verified', 3)
                assert [item['operation'] for item in role_traffic] == ['route', 'record']
                assert all(item['endpoint'] == hosts[mirror_origin][1] for item in role_traffic)
                print('single-provider inspection:', json.dumps({'traffic': role_traffic}), flush=True)
                checkpoint()
            try:
                observer().observe(operation_id)
                raise AssertionError('newer mirror was mistaken for the original source')
            except ValueError as error:
                assert 'strictly greater' in str(error)
            no_observation()
            try:
                observer(factories={mirror_origin: lambda: LocalSession(mirror_origin, hosts)}).observe(operation_id)
                raise AssertionError('wrong destination was accepted')
            except ValueError as error:
                assert 'not approved' in str(error)
            no_observation()
            print('mirror-only B and wrong-origin factory do not mark A', flush=True)
            checkpoint()

            # Stop the real original source process and check the port is closed.
            old_pid = hosts[source_origin][0].pid
            _stop(hosts[source_origin][0])
            with socket.socket() as probe:
                probe.settimeout(1)
                assert probe.connect_ex(('127.0.0.1', urlsplit(hosts[source_origin][1]).port)) != 0
            try:
                observer().observe(operation_id)
                raise AssertionError('offline source was accepted')
            except OSError:
                pass
            no_observation()
            restart_host(stack, hosts, source_origin)
            assert hosts[source_origin][0].pid != old_pid
            print('actual source outage fails closed; same store resumed by new process', flush=True)
            checkpoint()

            # B arrives at the original target through a local CAS import.
            imported = source.run('import', {'archive': archive_b, 'baseline': json.loads(baseline.encode())})
            assert imported['status'] == 'accepted'
            live, _ = _call(send, source_origin, head, 'inventory')
            assert live['reference'] == imported['reference'] and live['reference']['sequence'] == 3
            try:
                observer(deny=True).observe(operation_id)
                raise AssertionError('failed host origin binding was accepted')
            except ValueError as error:
                assert 'host loopback authentication unavailable' in str(error)
            no_observation()
            print('source serves real B; explicit host-origin authentication failure does not mark A', flush=True)
            checkpoint()

            started = monotonic()
            result = observer().observe(operation_id)
            elapsed = monotonic() - started
            assert result['status'] == 'observed' and result['observation']['reference'] == imported['reference']
            transcript = sessions[-1].calls
            assert [item[0]['query']['operation'] for item in transcript] == ['inventory', 'archive']
            stats = [{'operation': question['query']['operation'], 'request_bytes': reply['requestBytes'],
                      'response_bytes': reply['responseBytes'], 'elapsed_ms': round(seconds * 1000, 3)}
                     for question, reply, seconds in transcript]
            assert result['inventory_bytes'] == stats[0]['response_bytes']
            assert result['archive_bytes'] == stats[1]['response_bytes']
            historical = outbox.read_supersession(updater.scope, operation_id, source_origin)
            assert historical['verification'] == 'integrity_only' and historical['archive'] is not None
            print('observed:', json.dumps({'status': result['status'], 'source': source_origin,
                  'A_sequence': 2, 'B_reference': imported['reference'], 'operation_id': operation_id,
                  'authentication': 'host-controlled loopback only', 'observed_elapsed_ms': round(elapsed * 1000, 3),
                  'lookups': stats}), flush=True)

            checkpoint()
            # A genuinely new interpreter reads persisted history with networking forbidden.
            ctx = multiprocessing.get_context('spawn')
            queue = ctx.Queue()
            process = ctx.Process(target=read_history_child, args=(str(work / 'outbox.sqlite'), head,
                signed_a['authorization'], wasm, source_origin, operation_id, queue))
            process.start()
            try:
                deadline = monotonic() + 30
                while True:
                    checkpoint()
                    if monotonic() >= deadline:
                        raise RuntimeError('historical observer subprocess timed out')
                    try:
                        history = queue.get(timeout=1)
                        break
                    except Empty:
                        if not process.is_alive():
                            raise RuntimeError('historical observer exited without a response')
                while process.is_alive() and monotonic() < deadline:
                    checkpoint()
                    process.join(0.1)
                if process.is_alive():
                    raise RuntimeError('historical observer subprocess timed out')
                assert process.exitcode == 0 and history == ('ok', 'historical_observation', 'integrity_only')
            finally:
                try:
                    stop_history_child(process)
                finally:
                    queue.cancel_join_thread()
                    queue.close()
            print('new process reads historical integrity-only observation without network', flush=True)

            checkpoint()
            # A real source-store restoration is more than an attempted old import:
            # stop its process, restore the SQLite backup, and restart on same port.
            old_pid = hosts[source_origin][0].pid
            _stop(hosts[source_origin][0])
            replacement = work / 'source-s1-restore.sqlite'
            shutil.copyfile(backup, replacement)
            os.replace(replacement, source.store_path)
            restart_host(stack, hosts, source_origin)
            assert hosts[source_origin][0].pid != old_pid
            rolled_back, _ = _call(send, source_origin, head, 'inventory')
            assert rolled_back['reference']['sequence'] == 1
            later = observer(factories={source_origin: no_network}).observe(operation_id)
            assert (later['status'], later['verification']) == ('historical_observation', 'integrity_only')
            def never_send(*_):
                raise AssertionError('observed superseded A must not be sent after source rollback')
            suppressed = outbox.deliver(updater.scope, operation_id, source_origin,
                authorize=updater._authorize, verify=updater._verify, send=never_send, verify_receipt=lambda *_: True)
            checkpoint()
            assert suppressed == 'superseded'
            assert outbox.read_archive(updater.scope, operation_id) == raw_a
            print('restored source now serves S1; stored observation remains historical and A is not resent', flush=True)
            print('PASS: real BSV regtest, Zone WASM, three Overlay processes; local loopback identity only', flush=True)
            raise DemoStopped()

        try:
            run(checkout, native, node, child_policy=_policy(agent), child_successor_policy=_policy(successor),
                child_index=__import__('bsv_signed_zone_discovery').format_ynsindex(ORIGINS[:2]),
                child_bid=True, on_view=observe)
        except DemoStopped:
            pass
    checkpoint()
    print('isolated node, Overlay processes and temporary directory cleaned up', flush=True)


if __name__ == '__main__':
    previous_handler = signal.signal(signal.SIGTERM, request_stop)
    try:
        main()
    except StopRequested:
        print('SIGTERM: isolated node and Overlay cleanup completed', file=sys.stderr, flush=True)
        sys.exit(143)
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
