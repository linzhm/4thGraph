"""Local transfer of approved public examples only. No signer or service."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = {
    'tests/signed-zone-local.json': '5f1b8f5c340c0ad985061a5ec0a4c16235aa163653956e41fa0dcf317f778536',
    'scripts/namespace-app/heads.json': '41b48ce641d0c8d5ea360204be6334cfb3911d32bd0b7f51c0115a8a2273d86c',
    'scripts/namespace-app/proof.json': '56b087bce2b145006893a59ab34f280827c5d252614c0bb0a4fd0062c64985ed',
    '../reference/fixtures/claim-v11/base.hex.gz': '060ddbef0a0482c59d9510db882bb326bd7408b43fc3b2486e72eb37f603e827',
    '../reference/fixtures/claim-v11/transfer.hex.gz': '97f678f3fe5a9f932ef5858382a75dc9b8e4c44395263df8f76840c2701a9c54',
}
FILES = ('pay.mo/heads.json', 'pay.mo/proof.json', 'pay.mo/policy.txt',
         'pay.mo/packet.json', 'money-v11/base.hex', 'money-v11/transfer.hex')


def approved(name):
    raw = (ROOT / name).read_bytes()
    if sha256(raw).hexdigest() != PUBLIC[name]:
        raise ValueError('unapproved export material: ' + name)
    return raw


def export(path):
    signed = json.loads(approved('tests/signed-zone-local.json'))
    proof = approved('scripts/namespace-app/proof.json')
    packet = dict(authorization=signed['authorization'], snapshot=signed['snapshot'],
                  proof=json.loads(proof)['record'])
    data = [approved('scripts/namespace-app/heads.json'), proof, signed['policy'].encode(),
            json.dumps(packet, sort_keys=True, separators=(',', ':')).encode()]
    for group in ('base', 'transfer'):
        data.append(gzip.decompress(approved('../reference/fixtures/claim-v11/' + group + '.hex.gz')))
    with ZipFile(path, 'x', compression=ZIP_DEFLATED) as archive:
        for key, raw in zip(FILES, data, strict=True):
            archive.writestr(key, raw)
    return dict(chain_verified=False, scope='public_test_examples', resolution='unavailable',
                missing=['root_parent', 'same_name_lineage', 'trusted_checkpoint', 'block_coverage', 'unspent_paths'])


def read_saved(path):
    if path.stat().st_size > 2_000_000:
        raise ValueError('oversized fixture')
    with TemporaryDirectory() as work, ZipFile(path) as archive:
        if sorted(archive.namelist()) != sorted(FILES):
            raise ValueError('missing, extra or duplicate member')
        for key in FILES:
            dest = Path(work) / key
            dest.parent.mkdir(exist_ok=True)
            limit = 1_200_000 if key.endswith('.hex') else 65536
            with archive.open(key) as member:
                raw = member.read(limit + 1)
            if len(raw) > limit:
                raise ValueError('oversized member')
            dest.write_bytes(raw)
        proc = subprocess.run(['cargo', 'run', '--offline', '--locked', '--quiet', '--example',
                               'read_saved_owner', '--', work], cwd=ROOT, stdout=subprocess.PIPE, check=True)
        return json.loads(proc.stdout)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['export', 'import'])
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    try:
        result = (export if args.action == 'export' else read_saved)(args.path)
    except (OSError, ValueError, BadZipFile, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    print(json.dumps(result, sort_keys=True))
