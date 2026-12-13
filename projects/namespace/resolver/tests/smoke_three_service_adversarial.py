"""Exercise three-Overlay adversarial recovery against an isolated regtest.

This advances the public test signer outside the updater/outbox, imports signed
archives into local fixture stores, and kills the worker twice. Start a fresh
opt-in runner with --worker-restarts 2 or more first; never use real keys.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import signal
import sqlite3
import stat
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

if not __debug__:
    raise RuntimeError('this smoke requires assertions; do not use Python optimization')

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--url', default='http://127.0.0.1:8769')
base = parser.parse_args().url.rstrip('/')
parsed = urlsplit(base)
if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port
        or parsed.username is not None or parsed.password is not None or parsed.path or parsed.query or parsed.fragment):
    parser.error('expected an explicit loopback HTTP origin')


def action(role, name, **fields):
    payload = json.dumps({'role': role, 'action': name, **fields}).encode()
    request = Request(base + '/api/action', data=payload,
                      headers={'Origin': base, 'Content-Type': 'application/json'})
    with urlopen(request, timeout=120) as response:
        return json.load(response)


def worker():
    lines = subprocess.check_output(['lsof', '-nP', '-t', f'-iTCP:{parsed.port}', '-sTCP:LISTEN'], text=True).splitlines()
    if len(lines) != 1:
        raise RuntimeError('expected exactly one listening test worker')
    pid = int(lines[0])
    command = shlex.split(subprocess.check_output(['ps', '-p', str(pid), '-o', 'command='], text=True).strip())
    marker = command.index('--regtest-worker')
    if (marker < 1 or Path(command[marker - 1]).resolve() != ROOT / 'fourthgraph/namespace/role_demo_regtest.py'
            or int(command[marker + 3]) != parsed.port):
        raise RuntimeError('listener is not this checkout\'s explicit regtest worker')
    sidecar = Path(command[marker + 1]).resolve(strict=True)
    raw = sidecar.read_bytes()
    data = json.loads(raw)
    parent_pid = int(subprocess.check_output(['ps', '-p', str(pid), '-o', 'ppid='], text=True))
    parent = shlex.split(subprocess.check_output(['ps', '-p', str(parent_pid), '-o', 'command='], text=True).strip())
    runner = str(ROOT / 'fourthgraph/namespace/role_demo_regtest.py')
    if (runner not in [str(Path(item).resolve()) for item in parent if item.endswith('role_demo_regtest.py')]
            or '--enable-test-updates' not in parent or '--worker-restarts' not in parent
            or int(parent[parent.index('--worker-restarts') + 1]) < 2):
        raise RuntimeError('expected the opted-in runner with at least two allowed worker restarts')
    if (sha256(raw).hexdigest() != command[marker + 2] or sidecar.stat().st_uid != os.getuid()
            or stat.S_IMODE(sidecar.stat().st_mode) != 0o600 or stat.S_IMODE(sidecar.parent.stat().st_mode) != 0o700
            or data.get('schema') != 'yns.role-regtest-update/1' or not sidecar.parent.name.startswith('yns-role-demo-')
            or Path(data['demo']) != sidecar.parent / 'demo.json'
            or Path(data['signer']) != sidecar.parent / 'publisher.sqlite'
            or Path(data['outbox']) != sidecar.parent / 'outbox.sqlite'
            or (data['source'], data['mirror']) != ('https://new.yns.test', 'https://mirror.yns.test')):
        raise RuntimeError('worker is not using the pinned private test fixture')
    for index, entry in zip((1, 2), data['providers'], strict=True):
        path = sidecar.parent / f'provider-{index}' / 'provider.json'
        if Path(entry['path']) != path or sha256(path.read_bytes()).hexdigest() != entry['sha256']:
            raise RuntimeError('fixture provider does not match the pinned local configuration')
    demo_raw = Path(data['demo']).read_bytes()
    if sha256(demo_raw).hexdigest() != data['demo_sha256']:
        raise RuntimeError('fixture demo configuration digest mismatch')
    demo = json.loads(demo_raw)
    if (demo['chain_config']['chain'] != '0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206'
            or demo['name'] != 'api.pay.mo' or demo['kind'] != 'A'
            or (demo['time_low'], demo['time_high']) != (1004, 1004)):
        raise RuntimeError('expected the isolated fixed-slot regtest fixture')
    return pid, sidecar, data


def wait_restart(previous_pid, sidecar):
    deadline = monotonic() + 45
    while monotonic() < deadline:
        try:
            pid, current, _ = worker()
            if pid != previous_pid and current == sidecar:
                with urlopen(base + '/api/state', timeout=2) as response:
                    state = json.load(response)
                if 'operations' in state['capabilities']['holder']:
                    return pid
        except (OSError, ValueError, IndexError, subprocess.CalledProcessError, URLError):
            pass
        sleep(0.1)
    raise RuntimeError('worker did not restart in the same fixture')


def kill_restart():
    pid, sidecar, data = worker()
    os.kill(pid, signal.SIGKILL)
    next_pid = wait_restart(pid, sidecar)
    print(f'worker restarted {pid} -> {next_pid}; same private sidecar', flush=True)
    return sidecar, data


def interrupt_signing(publication_id, *, after_sign=False):
    pid, sidecar, data = worker()
    result, signed_bytes = {}, None
    signer_lock = sqlite3.connect(data['signer'], timeout=5)
    outbox_lock = None
    signer_lock.execute('BEGIN IMMEDIATE')
    def confirm():
        try:
            result['response'] = action('holder', 'confirm', publication_id=publication_id)
        except Exception as error:
            result['error'] = type(error).__name__
    thread = Thread(target=confirm, daemon=True)
    thread.start()
    try:
        deadline = monotonic() + 60
        while monotonic() < deadline:
            with sqlite3.connect(data['outbox'], timeout=2) as db:
                row = db.execute('SELECT state,archive FROM publications WHERE publication_id=?',
                                 (publication_id,)).fetchone()
            if row is not None and row[0] == 'signing' and row[1] is None:
                break
            if not thread.is_alive():
                raise RuntimeError(f'confirmation ended before interruption: {result}')
            sleep(0.05)
        else:
            raise RuntimeError('timed out waiting for durable signing state')
        if after_sign:
            # Block the outbox archive commit while allowing the signer commit.
            outbox_lock = sqlite3.connect(data['outbox'], timeout=5)
            outbox_lock.execute('BEGIN IMMEDIATE')
            signer_lock.rollback()
            deadline = monotonic() + 8
            while monotonic() < deadline:
                with sqlite3.connect(data['signer'], timeout=2) as db:
                    row = db.execute('SELECT sequence,snapshot FROM signed_zone_publications WHERE publication_id=?',
                                     (bytes.fromhex(publication_id),)).fetchone()
                if row is not None:
                    if row[0] != 3 or not isinstance(row[1], bytes):
                        raise RuntimeError('unexpected signer commit')
                    signed_bytes = row[1]
                    break
                if not thread.is_alive():
                    raise RuntimeError(f'confirmation ended before signer commit: {result}')
                sleep(0.02)
            else:
                raise RuntimeError('timed out waiting for signer commit')
        os.kill(pid, signal.SIGKILL)
    finally:
        signer_lock.rollback()
        signer_lock.close()
        if outbox_lock is not None:
            outbox_lock.rollback()
            outbox_lock.close()
    thread.join(15)
    if thread.is_alive() or 'response' in result:
        raise RuntimeError(f'interrupted request did not fail as expected: {result}')
    next_pid = wait_restart(pid, sidecar)
    phase = 'after committed signature' if after_sign else 'before signature'
    print(f'worker killed {phase}, with outbox signing: {pid} -> {next_pid}', flush=True)
    return signed_bytes


def fixture_identity():
    _, sidecar, data = worker()
    containers = json.loads(subprocess.check_output(['container', 'list', '--format', 'json']))
    nodes = [item for item in containers if item['status']['state'] == 'running'
             and any(Path(mount.get('source', '')).resolve() == sidecar.parent / 'node'
                     for mount in item['configuration'].get('mounts', []))]
    expected_image = 'docker.io/bitcoinsv/bitcoin-sv@sha256:d96fe4786a00e5fc10bc9e0e76a6006376f9472d4eb74d07e4c1e0d019493d33'
    if (len(nodes) != 1 or nodes[0]['configuration']['image']['reference'] != expected_image
            or nodes[0]['configuration']['initProcess']['executable'] != '/usr/local/bin/bitcoind'
            or '-regtest' not in nodes[0]['configuration']['initProcess']['arguments']):
        raise RuntimeError('expected the approved isolated Apple Container regtest node')
    endpoints = json.loads(Path(data['demo']).read_bytes())['providers']
    expected_origins = ('https://old.yns.test', 'https://new.yns.test', 'https://mirror.yns.test')
    if tuple(endpoints) != expected_origins or len(set(endpoints.values())) != 3:
        raise RuntimeError('expected three distinct configured local Overlay services')
    hosts = {}
    for index, (origin, endpoint) in enumerate(endpoints.items()):
        parsed_endpoint = urlsplit(endpoint)
        if parsed_endpoint.scheme != 'http' or parsed_endpoint.hostname != '127.0.0.1' or not parsed_endpoint.port:
            raise RuntimeError('Overlay must use a loopback endpoint')
        port = parsed_endpoint.port
        pids = subprocess.check_output(['lsof', '-nP', '-t', f'-iTCP:{port}', '-sTCP:LISTEN'], text=True).splitlines()
        if len(pids) != 1:
            raise RuntimeError('expected one process for each configured Overlay')
        process_command = subprocess.check_output(['ps', '-p', pids[0], '-o', 'command='], text=True)
        if (str(ROOT / 'fourthgraph/namespace/overlay/host.mjs') not in process_command
                or str(sidecar.parent / f'provider-{index}' / 'provider.json') not in process_command):
            raise RuntimeError('Overlay process does not match the pinned fixture')
        hosts[origin] = int(pids[0])
    return {'sidecar': str(sidecar), 'sidecar_sha256': sha256(sidecar.read_bytes()).hexdigest(),
            'signer_inode': Path(data['signer']).stat().st_ino, 'outbox_inode': Path(data['outbox']).stat().st_ino,
            'node_container': nodes[0]['id'], 'overlay_pids': hosts}


# All signer keys here are the public scalar-35 regtest fixture, never real keys.
from copy import deepcopy
sys.path[:0] = [str(ROOT / 'fourthgraph/namespace'), str(ROOT / 'python')]
from cryptography.hazmat.primitives.asymmetric import ec
from bsv_offchain_resolution import check_archive
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_overlay_client import _call, loopback_lookup
from bsv_zone_io import wasm_state
from role_demo_update import DemoZoneUpdater
from yns_offchain_signer import SnapshotSigner
from yns_zone_outbox import ZoneOutbox
from yns_offchain_wire import compressed_public_key, parse_policy


def rejected(name, body, expected):
    try:
        action('holder', name, **body)
    except HTTPError as error:
        with error:
            data = json.load(error)
        if (error.code != 400 or type(data) is not dict or type(data.get('error')) is not str
                or expected not in data['error']):
            raise AssertionError(f'unexpected HTTP {error.code}: {data}')
        print('rejected:', name, 'HTTP', error.code, data, flush=True)
        return data
    raise AssertionError(f'{name} should have been rejected: {expected}')


pid, sidecar, fixture = worker()
identity = fixture_identity()
endpoints = json.loads(Path(fixture['demo']).read_bytes())['providers']
source_config = json.loads(Path(fixture['providers'][0]['path']).read_bytes())
mirror_config = json.loads(Path(fixture['providers'][1]['path']).read_bytes())
source = SignedOverlayBackend(source_config, Path(fixture['providers'][0]['path']).parent)
mirror = SignedOverlayBackend(mirror_config, Path(fixture['providers'][1]['path']).parent)
assert source.authority == mirror.authority
head = source.authority
signer = SnapshotSigner(fixture['signer'])
outbox = ZoneOutbox(fixture['outbox'])
agent = ec.derive_private_key(35, ec.SECP256K1())
if parse_policy(head.policy_value)['agent_pubkey'] != compressed_public_key(agent):
    raise RuntimeError('the authorized agent is not the public regtest fixture key')
initial = source._current()
assert initial is not None
s1ref, _, s1, _ = initial
assert s1ref.sequence == 1
print('fixture:', json.dumps(identity), flush=True)
print('S1 reference:', s1ref.encode().decode(), flush=True)

def send(origin, question):
    return loopback_lookup(endpoints[origin], question)

updater = DemoZoneUpdater(source=source, mirror=mirror, source_origin=fixture['source'],
                          mirror_origin=fixture['mirror'], send=send, wasm=source.wasm,
                          signer=signer, outbox=outbox, lock_path=Path(fixture['lock']),
                          agent_key=agent, authorization=s1['authorization'], time_low=1004, time_high=1004)

# Persist A exactly as the real updater would, but stop before any signature.
a = action('holder', 'preview', value='192.0.2.60')
a_detail = action('holder', 'inspect_operation', publication_id=a['publication_id'])
assert a_detail['status'] == 'preview'
assert updater._authorize(updater.scope, a_detail['intent'])
outbox.enqueue(updater.scope, a['publication_id'], a_detail['intent'], [fixture['source']],
               authorize=updater._authorize, baseline=a_detail['baseline'] | {'source': fixture['source']})
assert outbox.operation(updater.scope, a['publication_id'])['state'] == 'queued'
print('A is durably queued on independently verified S1; no signature created', flush=True)

# This explicitly simulates another authorized publisher using the same durable
# signer; it intentionally bypasses the normal single updater/outbox writer.
records = deepcopy(s1['records'])
next(row for row in records if row['key'] == {'relative': 'api', 'kind': 'A'})['value'] = '192.0.2.58'
zone_root = wasm_state(source.wasm, 'zone_root', records=records)['zone']
body = s1['snapshot']['body']
competitor_id = 'ab' * 16
snapshot = signer.prepare(head.policy_value, head.context, head.owner_hash160, s1['authorization'],
                          publication_id=competitor_id, zone_root=zone_root, not_before=body['not_before'],
                          not_after=body['not_after'], ttl=body['ttl'], agent_key=agent, time_low=1004, time_high=1004,
                          baseline={'scope': s1ref.scope, 'sequence': s1ref.sequence, 'snapshot_digest': s1ref.snapshot_digest})
s2 = {'authorization': s1['authorization'], 'snapshot': snapshot, 'records': records}
checked = check_archive(source.wasm, head, **s2, time_low=1004, time_high=1004)
assert snapshot['body']['sequence'] == checked['sequence'] == 2
for origin in (fixture['source'], fixture['mirror']):
    offered, _ = _call(send, origin, head, 'inventory')
    assert offered['reference']['sequence'] == 1
rejected('preview', {'value': '192.0.2.61'}, 'signer head differs')
print('valid S2 already signed while both independently queried Overlay archives remain S1', flush=True)

# Mirror-only S2 is genuinely imported and served by the separate Overlay.
mirror_receipt = mirror.run('import', {'archive': s2})
assert mirror_receipt['status'] == 'accepted'
mirror_live, _ = _call(send, fixture['mirror'], head, 'inventory')
source_live, _ = _call(send, fixture['source'], head, 'inventory')
assert mirror_live['reference'] == mirror_receipt['reference'] and source_live['reference']['sequence'] == 1
rejected('preview', {'value': '192.0.2.61'}, 'mirror has a newer')
print('mirror S2 reference:', json.dumps(mirror_live['reference']), 'source sequence:', source_live['reference']['sequence'], flush=True)

# Advance the source through its real CAS, then prove A cannot allocate S3 after restart.
source_receipt = source.run('import', {'archive': s2, 'baseline': json.loads(s1ref.encode())})
assert source_receipt['status'] == 'accepted'
source_live, _ = _call(send, fixture['source'], head, 'inventory')
assert source_live['reference'] == source_receipt['reference'] == mirror_live['reference']
print('source S2 reference:', json.dumps(source_live['reference']), flush=True)
kill_restart()
old = action('holder', 'inspect_operation', publication_id=a['publication_id'])
assert old['state'] == 'queued' and old['source_check'] == 'different'
rejected('confirm', {'publication_id': a['publication_id']}, 'source changed before signing')
with sqlite3.connect(fixture['signer']) as db:
    assert db.execute('SELECT COUNT(*) FROM signed_zone_publications WHERE scope=? AND publication_id=?',
                      (bytes.fromhex(updater.scope), bytes.fromhex(a['publication_id']))).fetchone()[0] == 0
    assert db.execute('SELECT MAX(sequence) FROM signed_zone_publications WHERE scope=?',
                      (bytes.fromhex(updater.scope),)).fetchone()[0] == 2
print('after worker restart, queued S1 intent rejected against live S2; no S3 signature', flush=True)

# Preserve the old intent and fence it before testing another publication.
old_cancel = action('holder', 'cancel', publication_id=a['publication_id'])
assert old_cancel['status'] == 'abandoned' and old_cancel['signed_sequence'] is None
assert action('holder', 'inspect_operation', publication_id=a['publication_id'])['fence_status'] == 'verified'

# Lose the response after the true signer commits S3, before outbox archives it.
c = action('holder', 'preview', value='192.0.2.59')
signed_bytes = interrupt_signing(c['publication_id'], after_sign=True)
assert signed_bytes is not None
pending = action('holder', 'inspect_operation', publication_id=c['publication_id'])
assert pending['state'] == 'signing' and pending['source_check'] == 'matches_baseline'
recovered = action('holder', 'confirm', publication_id=c['publication_id'])
assert (recovered['status'], recovered['sequence']) == ('published', 3)
with sqlite3.connect(fixture['outbox']) as db:
    raw = db.execute('SELECT archive FROM publications WHERE scope=? AND publication_id=?',
                     (updater.scope, c['publication_id'])).fetchone()[0]
restored = json.dumps(json.loads(raw)['snapshot'], sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
assert restored == signed_bytes
assert action('holder', 'confirm', publication_id=c['publication_id'])['reference'] == recovered['reference']
assert action('holder', 'inspect_operation', publication_id=a['publication_id'])['state'] == 'abandoned'
for origin, sequence in (('https://old.yns.test', 1), (fixture['source'], 3), (fixture['mirror'], 2)):
    live, _ = _call(send, origin, head, 'inventory')
    assert live['reference']['sequence'] == sequence
    print('final live Overlay:', origin, 'sequence', sequence, flush=True)
assert fixture_identity() == identity
print('same ID recovered exact committed S3 signature after lost response; A remains fenced:',
      json.dumps({'old_id': a['publication_id'], 'new_id': c['publication_id'], 's3': recovered['reference']}), flush=True)
print('PASS: four adversarial cases on real signer, WASM, isolated BSV node and three live Overlay processes', flush=True)
