"""Exercise a fresh opt-in regtest runner; changes its fixture Zone."""
import argparse
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--url', default='http://127.0.0.1:8769')
base = parser.parse_args().url.rstrip('/')
parsed = urlsplit(base)
if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port
        or parsed.username is not None or parsed.password is not None or parsed.path or parsed.query or parsed.fragment):
    parser.error('expected an explicit loopback HTTP origin')
def get():
    with urlopen(base + '/api/state', timeout=180) as response:
        return json.load(response)
def act(role, action, **fields):
    payload = json.dumps({'role': role, 'action': action, **fields}).encode()
    request = Request(base + '/api/action', data=payload,
                      headers={'Origin': base, 'Content-Type': 'application/json'})
    with urlopen(request, timeout=180) as response:
        result = json.load(response)
    print(role, action, json.dumps(result, ensure_ascii=False), flush=True)
    return result
state = get()
print('STATE', json.dumps(state), flush=True)
assert {'inspect', 'preview', 'confirm', 'reconcile'} <= set(state['capabilities']['holder'])
assert any('frozen simulated time' in item for item in state['limitations'])
assert 'signed answer cache uses fixed simulated view and time' in state['limitations']
assert act('root', 'verify')['status'] == 'verified'
assert act('holder', 'inspect')['status'] == 'verified'
visitor = act('visitor', 'resolve', compare_sources=True)
assert (visitor['status'], visitor['sequence'], visitor['value']) == ('record', 1, '192.0.2.57')
cached = act('visitor', 'resolve')
assert (cached['status'], cached['sequence'], cached['ns_source'], cached['sources']) == ('record', 1, 'cache', [])
initial = act('server', 'inspect', provider='https://mirror.yns.test')
assert initial['status'] == 'verified' and initial['answer']['value'] == '192.0.2.57'
assert initial['answer']['sequence'] == 1
preview = act('holder', 'preview', value='192.0.2.58')
assert preview['status'] == 'preview' and (preview['old_value'], preview['new_value']) == ('192.0.2.57', '192.0.2.58')
stale_preview = act('holder', 'preview', value='192.0.2.59')
published = act('holder', 'confirm', publication_id=preview['publication_id'])
assert published['status'] == 'published' and published['sequence'] == 2
visitor = act('visitor', 'resolve', compare_sources=True)
assert (visitor['status'], visitor['sequence'], visitor['value']) == ('record', 2, '192.0.2.58')
cached = act('visitor', 'resolve')
assert (cached['status'], cached['sequence'], cached['ns_source'], cached['sources']) == ('record', 2, 'cache', [])
try:
    act('holder', 'confirm', publication_id=stale_preview['publication_id'])
    raise AssertionError('outdated preview was accepted')
except HTTPError as error:
    assert error.code == 409
    body = json.load(error)
    assert body['status'] == 'preview_stale'
    print('stale preview rejected:', json.dumps(body), flush=True)
repeated = act('holder', 'confirm', publication_id=preview['publication_id'])
assert repeated['status'] == 'published' and repeated['reference'] == published['reference']
source = act('server', 'inspect', provider='https://new.yns.test')
assert source['status'] == 'verified' and source['answer']['value'] == '192.0.2.58' and source['answer']['sequence'] == 2
stale = act('server', 'inspect', provider='https://mirror.yns.test')
assert stale['status'] != 'verified'
sync = act('holder', 'reconcile')
assert sync['status'] == 'accepted' and sync['sequence'] == 2
again = act('holder', 'reconcile')
assert again['status'] == 'duplicate' and again['sequence'] == 2
mirror = act('server', 'inspect', provider='https://mirror.yns.test')
assert mirror['status'] == 'verified' and mirror['answer']['value'] == '192.0.2.58' and mirror['answer']['sequence'] == 2
assert mirror['answer']['snapshot_digest'] == source['answer']['snapshot_digest']
print('PASS: all four roles, online S1 -> S2, stale preview rejected, retry, stale mirror rejected, BRC-24 reconcile, duplicate, independent verification')
