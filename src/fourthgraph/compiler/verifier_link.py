"""Link a pinned Groth16 Forth backend into a ScriptBuilder entry."""

from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.script import script_operations
from fourthgraph.verification.bls12381.build import ArithmeticPlan, ForthVerifier
from fourthgraph.verification.bls12381.field import read_fp2_source
from fourthgraph.verification.bls12381.verifier import input_sources


def unique_fields(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f'duplicate Groth16 link field {name!r}')
        result[name] = value
    return result


class Groth16Link:
    """Append an asserting verifier; its runtime witness ABI remains unchanged."""

    def __init__(self, path):
        path = Path(path).resolve()
        raw = path.read_bytes()
        config = json.loads(raw, object_pairs_hook=unique_fields)
        required = {'source', 'source_sha256', 'libraries', 'entry', 'verification_key',
                    'verification_key_sha256', 'public_inputs', 'script_era', 'witness_layout', 'arithmetic_plan'}
        if not isinstance(config, dict) or set(config) not in (required, required | {'fp2_kernel_sha256'}):
            raise ValueError('Groth16 link configuration requires exactly the documented fields')
        if not isinstance(config['libraries'], dict):
            raise ValueError('Groth16 libraries must be a name-to-SHA256 map')
        entry = config['entry']
        if not isinstance(entry, str) or not entry.strip():
            raise ValueError('Groth16 entry must be a non-empty string')
        source = (path.parent / config['source']).resolve()
        key = (path.parent / config['verification_key']).resolve()
        source_bytes, key_bytes = source.read_bytes(), key.read_bytes()
        if sha256(source_bytes).hexdigest() != config['source_sha256']:
            raise ValueError('Groth16 Forth source SHA256 does not match configuration')
        if sha256(key_bytes).hexdigest() != config['verification_key_sha256']:
            raise ValueError('Groth16 verification key SHA256 does not match configuration')
        fp2_source = read_fp2_source()
        self.fp2_kernel_digest = sha256(fp2_source).hexdigest()
        if 'fp2_kernel_sha256' in config and config['fp2_kernel_sha256'] != self.fp2_kernel_digest:
            raise ValueError('Groth16 Fp2 kernel SHA256 does not match configuration')
        self.verifier = ForthVerifier(key_bytes, source_bytes, source_path=source, entry=entry,
                                      script_era=config['script_era'], witness_layout=config['witness_layout'],
                                      plan=ArithmeticPlan(**config['arithmetic_plan']), fp2_source=fp2_source)
        imports = {item.name: item.sha256 for item in self.verifier.libraries}
        if imports != config['libraries']:
            raise ValueError('Groth16 Forth library SHA256 set does not match configuration')
        self.inputs = input_sources(json.dumps(config['public_inputs']))
        # Validate source count and ranges before compiling or writing a candidate.
        self.verifier.sources(self.inputs)
        self.config_digest = sha256(raw).hexdigest()
        self.key_digest = config['verification_key_sha256']
        self.source_digest = config['source_sha256']
        self.entry = entry
        self.public_inputs = config['public_inputs']
        self.era = config['script_era']
        self.layout = config['witness_layout']
        self.used = False
        self.component = None

    def append(self, script):
        if self.component is None:
            self.component = self.verifier.compile(self.inputs, compact=True)
        self.used = True
        return script + self.component

    def in_script(self, script):
        if not self.component:
            return False
        offset = 0
        for operation in script_operations(script):
            if script.startswith(self.component, offset):
                return True
            offset += len(operation)
        return False

    def describe(self):
        return {'configuration_sha256': self.config_digest, 'source_sha256': self.source_digest,
                'verification_key_sha256': self.key_digest, 'script_era': self.era,
                'fp2_kernel_sha256': self.fp2_kernel_digest,
                'witness_layout': self.layout, 'entry': self.entry, 'public_inputs': self.public_inputs,
                'script_bytes': len(self.component),
                'script_sha256': sha256(self.component).hexdigest()}


def groth16_link(path):
    return Groth16Link(path)
