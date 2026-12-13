"""Link an approved, fixed-lock verifier package without rebuilding its WASM."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fourthgraph.verification.bls12377.field import R
from fourthgraph.verification.bls12377.template import CLAIM_PACKET_BYTES, SCALAR_BYTES

from fourthgraph.bsv.script import asm, push
from fourthgraph.compiler.verifier_link import unique_fields
from fourthgraph.workflow.project_contract import ProjectContract, checked_file

DOMAIN = b'4thGraph proof template v1\0'


class VerifierPackageLink:
    """Reuse a v1 package only when the emitted Forth lock is its exact lock."""

    def __init__(self, path):
        path = Path(path).resolve()
        raw = path.read_bytes()
        config = json.loads(raw, object_pairs_hook=unique_fields)
        fields = {'manifest', 'manifest_sha256', 'curve', 'vk_sha256', 'script_era',
                  'public_arity', 'public_codec'}
        if not isinstance(config, dict) or set(config) != fields:
            raise ValueError('verifier package configuration requires exactly the documented fields')
        if (config['curve'] != 'bls12-377' or config['script_era'] != 'chronicle'
                or config['public_codec'] != 'unsigned-fr-le32'
                or type(config['public_arity']) is not int or config['public_arity'] < 1):
            raise ValueError('unsupported verifier curve, era or public-input codec')
        manifest_path = (path.parent / config['manifest']).resolve()
        # Reject ambiguous manifests even when their raw digest was approved.
        manifest = json.loads(manifest_path.read_bytes(), object_pairs_hook=unique_fields)
        if not isinstance(manifest, dict):
            raise ValueError('verifier package manifest must be an object')
        self.host = ProjectContract(manifest_path, config['manifest_sha256'])
        self.manifest_path = manifest_path
        if self.host.package != manifest:
            raise ValueError('verifier package manifest changed during validation')
        if manifest.get('parameters') != [] or 'build_script_pubkey' not in self.host.optional_exports:
            raise ValueError('verifier package must expose fixed lock and build_script_pubkey')
        path_rule = {'mode': 65, 'script_code_offset': 0, 'signatures': 0,
                     'authorizations': ['groth16-proof-packet']}
        if manifest.get('paths') != {'verify': path_rule}:
            raise ValueError('unsupported verifier package spend-path or witness layout')
        descriptor_path = checked_file(manifest_path.parent, manifest['template'])
        descriptor = json.loads(descriptor_path.read_bytes(), object_pairs_hook=unique_fields)
        if not isinstance(descriptor, dict):
            raise ValueError('verifier package descriptor must be an object')
        expected_profile = 'groth16-bls12-377-fixed-vk-chronicle-v1'
        if (descriptor.get('abi') != 'fourthgraph-proof-template-v1'
                or descriptor.get('profile') != expected_profile or manifest.get('profile') != expected_profile
                or descriptor.get('script_era') != config['script_era'] or manifest.get('script_era') != config['script_era']
                or descriptor.get('vk_sha256') != config['vk_sha256']
                or descriptor.get('public_arity') != config['public_arity']
                or descriptor.get('public_codec') != config['public_codec']
                or descriptor.get('fr_modulus_le') != R.to_bytes(SCALAR_BYTES, 'little').hex()
                or descriptor.get('packet_bytes') != CLAIM_PACKET_BYTES + config['public_arity'] * SCALAR_BYTES):
            raise ValueError('verifier package curve, VK, era or public-input schema mismatch')
        identity = descriptor.get('template_id')
        if identity != manifest.get('template_id') or identity != manifest.get('template_version'):
            raise ValueError('verifier template identity mismatch')
        content = {key: value for key, value in descriptor.items()
                   if key not in ('template_id', 'lock_sha256', 'lock_bytes')}
        canonical = json.dumps(content, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
        if sha256(DOMAIN + canonical).hexdigest() != identity:
            raise ValueError('verifier descriptor commitment mismatch')
        lock = self.host.template
        prefix = push(bytes.fromhex(identity)) + asm('OP_DROP')
        if (not lock.startswith(prefix) or sha256(lock[len(prefix):]).hexdigest() != descriptor.get('body_sha256')
                or sha256(lock).hexdigest() != descriptor.get('lock_sha256')
                or len(lock) != descriptor.get('lock_bytes')):
            raise ValueError('verifier package lock and descriptor mismatch')
        for field in ('script', 'module', 'template', 'listing', 'fixtures'):
            entry = manifest[field]
            file = checked_file(manifest_path.parent, entry)
            if type(entry.get('bytes')) is not int or file.stat().st_size != entry['bytes']:
                raise ValueError('verifier package artifact size mismatch: ' + field)
        self.component = lock
        self.config_digest = sha256(raw).hexdigest()
        self.manifest = manifest
        self.used = False

    def append(self, script):
        self.used = True
        return script + self.component

    def in_script(self, script):
        # Existing WASM authenticates the entire lock: reject every wrapper or extra byte.
        return self.used and script == self.component

    def write_bundle(self, output):
        """Copy only hash-checked existing artifacts; never overwrite a package."""
        output = Path(output).resolve()
        if output.exists():
            raise ValueError('package output already exists')
        output.parent.mkdir(parents=True, exist_ok=True)
        manifest_raw = self.manifest_path.read_bytes()
        if sha256(manifest_raw).hexdigest() != self.host.digest:
            raise ValueError('approved manifest changed during build')
        with TemporaryDirectory(dir=output.parent) as temporary:
            stage = Path(temporary) / 'package'
            stage.mkdir()
            (stage / 'manifest.json').write_bytes(manifest_raw)
            names = {'manifest.json'}
            for field in ('script', 'module', 'template', 'listing', 'fixtures'):
                entry = self.manifest[field]
                name = entry['file']
                if Path(name).name != name or name in names:
                    raise ValueError('package artifacts must have distinct flat names')
                names.add(name)
                content = checked_file(self.manifest_path.parent, entry).read_bytes()
                if len(content) != entry['bytes'] or sha256(content).hexdigest() != entry['sha256']:
                    raise ValueError('package artifact changed during build')
                (stage / name).write_bytes(content)
            stage.rename(output)

    def describe(self):
        m = self.manifest
        return {'configuration_sha256': self.config_digest, 'manifest_sha256': self.host.digest,
                'profile': m['profile'], 'template_version': m['template_version'],
                'script_sha256': m['script']['sha256'], 'script_bytes': len(self.component),
                'asm_sha256': m['listing']['sha256'], 'wasm_sha256': m['module']['sha256'],
                'scope': 'exact approved full lock; reused project contract package'}
