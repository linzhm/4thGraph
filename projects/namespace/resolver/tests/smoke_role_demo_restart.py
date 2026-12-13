"""Exercise real worker crashes and recovery in an opt-in local regtest runner.

This mutates the test Zone and kills exactly the runner's local test worker
three times. Start a fresh runner with --worker-restarts 3 first.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import signal
import sqlite3
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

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
    data = json.loads(sidecar.read_bytes())
    if (data.get('schema') != 'yns.role-regtest-update/1' or not sidecar.parent.name.startswith('yns-role-demo-')
            or Path(data['signer']) != sidecar.parent / 'publisher.sqlite'
            or Path(data['outbox']) != sidecar.parent / 'outbox.sqlite'):
        raise RuntimeError('worker is not using the expected private fixture')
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
    nodes = [item['id'] for item in containers if item['status']['state'] == 'running'
             and any(Path(mount.get('source', '')).resolve() == sidecar.parent / 'node'
                     for mount in item['configuration'].get('mounts', []))]
    if len(nodes) != 1:
        raise RuntimeError('expected the actual isolated regtest node')
    endpoints = json.loads(Path(data['demo']).read_bytes())['providers']
    hosts = {}
    for origin, endpoint in endpoints.items():
        port = urlsplit(endpoint).port
        pids = subprocess.check_output(['lsof', '-nP', '-t', f'-iTCP:{port}', '-sTCP:LISTEN'], text=True).splitlines()
        if len(pids) != 1:
            raise RuntimeError('expected one process for each configured Overlay')
        hosts[origin] = int(pids[0])
    return {'sidecar': str(sidecar), 'sidecar_sha256': sha256(sidecar.read_bytes()).hexdigest(),
            'signer_inode': Path(data['signer']).stat().st_ino, 'outbox_inode': Path(data['outbox']).stat().st_ino,
            'node_container': nodes[0], 'overlay_pids': hosts}


with urlopen(base + '/api/state', timeout=10) as response:
    state = json.load(response)
assert all(name in state['capabilities']['holder'] for name in ('preview', 'confirm', 'operations', 'inspect_operation', 'cancel'))
identity = fixture_identity()
initial = action('server', 'inspect', provider='https://new.yns.test')
assert initial['status'] == 'verified' and initial['answer']['value'] == '192.0.2.57'
assert initial['answer']['sequence'] == 1
first = action('holder', 'preview', value='192.0.2.58')
published = action('holder', 'confirm', publication_id=first['publication_id'])
assert published['status'] == 'published' and published['sequence'] == 2
volatile = action('holder', 'preview', value='192.0.2.60')['publication_id']
sidecar, fixture = kill_restart()
listing = action('holder', 'operations')
record = next(item for item in listing['items'] if item['publication_id'] == first['publication_id'])
assert record['state'] == 'ready' and any(d['destination'] == 'https://new.yns.test' and d['delivered'] for d in record['destinations'])
assert all(item['publication_id'] != volatile for item in listing['previews'])
observed = action('holder', 'inspect_operation', publication_id=first['publication_id'])
assert observed['source_check'] == 'matches_archive' and observed['archive_time'] == 'valid'
retry = action('holder', 'confirm', publication_id=first['publication_id'])
assert retry['reference'] == published['reference']
print('S2 persisted: historical delivered, live source matches exact archive, same ID retries identically; volatile preview gone', flush=True)

resume = action('holder', 'preview', value='192.0.2.59')
signed_bytes = interrupt_signing(resume['publication_id'], after_sign=True)
assert signed_bytes is not None
checked = action('holder', 'inspect_operation', publication_id=resume['publication_id'])
assert checked['state'] == 'signing' and checked['source_check'] == 'matches_baseline'
resumed = action('holder', 'confirm', publication_id=resume['publication_id'])
assert (resumed['status'], resumed['sequence']) == ('published', 3)
with sqlite3.connect(fixture['outbox']) as db:
    raw_archive = db.execute('SELECT archive FROM publications WHERE publication_id=?', (resume['publication_id'],)).fetchone()[0]
restored_snapshot = json.dumps(json.loads(raw_archive)['snapshot'], sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
assert restored_snapshot == signed_bytes
old = action('holder', 'inspect_operation', publication_id=first['publication_id'])
assert old['source_check'] == 'different' and any(d['destination'] == 'https://new.yns.test' and d['delivered'] for d in old['destinations'])
try:
    action('holder', 'confirm', publication_id=first['publication_id'])
except HTTPError as error:
    assert error.code in (400, 409)
else:
    raise AssertionError('old delivered S2 was reasserted after S3')
print('committed signature recovered byte-for-byte as S3; delivered S2 is historical and cannot be reasserted', flush=True)

cancel = action('holder', 'preview', value='192.0.2.60')
interrupt_signing(cancel['publication_id'])
checked = action('holder', 'inspect_operation', publication_id=cancel['publication_id'])
assert checked['state'] == 'signing' and checked['source_check'] == 'matches_baseline'
result = action('holder', 'cancel', publication_id=cancel['publication_id'])
assert result['status'] == 'abandoned' and result['signed_sequence'] is None
observed = action('holder', 'inspect_operation', publication_id=cancel['publication_id'])
assert observed['state'] == 'abandoned' and observed['fence_status'] == 'verified'
assert observed['signed_sequence'] is None
try:
    action('holder', 'confirm', publication_id=cancel['publication_id'])
except HTTPError as error:
    assert error.code in (400, 409)
else:
    raise AssertionError('fenced publication unexpectedly signed')
current = action('server', 'inspect', provider='https://new.yns.test')
assert current['status'] == 'verified' and current['answer']['sequence'] == 3
assert current['answer']['value'] == '192.0.2.59'
print('fenced unfinished operation cannot sign; source remains S3', flush=True)
assert fixture_identity() == identity
print('verified unchanged fixture:', json.dumps(identity), flush=True)
print('PASS: three real worker deaths with the same regtest node, sidecar, signer and outbox', flush=True)
