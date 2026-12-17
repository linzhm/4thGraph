"""Read the pinned YNS #85 measurement only. Never import its regtest harness.

The receipt contains sizes, not the route/record bodies or child BEEF sent
to each host. Reverification needs both selected views, accepted headers,
parent/child issuance and transfer originals, inclusion and unspent evidence.
The fixed-slot on-chain Zone also cannot supply signed_zone::Publication.
"""
import json
from pathlib import Path
import subprocess
import sys

REV = 'ffd78b30cee104bf4b2fd7e128d6cb26c34c38ca'


def read(path):
    return subprocess.check_output(['git', '--no-lazy-fetch', '-C', str(Path(sys.argv[1])),
                                    'show', REV + ':' + path], text=True)


def require(condition, label):
    if not condition:
        raise ValueError(label)


source = read('tests/test_bsv_node_view_regtest.py')
require('api.pay.mo' in source and "['child']['beef']" in source, 'unexpected source')
data = json.loads(read('docs/measurements/node-view-resolution-2026-12-08.json'))
require(data['scope'] == 'local fixed-slot on-chain Zone fixture', 'profile')
events = data['overlay_lookup_bodies']
require(len(events) == 6, 'event count')
targets = [
    '59645cb5ccecccaf9110ef419204735bab751bff562905239c8cef1ab5c02ea7',
    '2467d4819aa10369fc5c7baccd9bbc977d000489282bc06a166f5b07d5ceea09',
]
points = [
    '6eadc8d9b0e9ac475c753f0159d489420ba218656fe50bbec58c39b2c48547c5:0',
    'ee93533a8d91f32bae4e90faabc7e812ee7a784aba3d2a598be4c2aa80a18ddd:0',
]
for i, stage in enumerate(('cold', 'warm', 'explicit_refresh', 'new_view_old_provider',
                           'new_view_new_provider', 'new_view_warm')):
    event = events[i]
    view = i // 3
    require((event['stage'], event['height'], event['target']) ==
            (stage, 114 + view, targets[view]), stage)
    expected = ('evidence_unavailable', None) if i == 3 else ('record', points[view])
    require((event['result'], event['control_outpoint']) == expected, stage)
    traffic = [(r['operation'], r['outputs']) for r in event['requests']]
    expected_calls = [('route', 0)] if i == 3 else (
        [] if i in (1, 5) else [('route', 1), ('record', 1)])
    require(traffic == expected_calls, stage)
    print(stage, event['height'], event['result'], len(traffic))
print('receipt_only chain_verified=false')
