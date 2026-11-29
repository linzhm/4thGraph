"""Independent WASM checker for a bounded exact real-coefficient quadratic."""
from hashlib import sha256
from importlib.metadata import version
import re
import struct
from math import isqrt

from fourthgraph.workflow.formula_constraints import typed_model_digest
from fourthgraph.workflow.forth_quadratic import COEFFICIENT_LIMIT
from fourthgraph.workflow.path_verify import PathError

# Coefficients are bounded before negation or multiplication. At M=1358187913,
# the largest discriminant is 5*M*M=9223372035096477845 < 2**63, and
# its integer square root is 3037000499. Its square fits i64, but the next
# square does not. After checking the witness range, floor^2 <= rad and
# rad/(floor+1) < floor+1 establish floor(sqrt(rad)) without overflow.
# Both rad and floor+1 are nonnegative, with floor+1 always nonzero.
# User-supplied root fields are compared, never multiplied or negated.
WAT = r'''(module
 (memory (export "memory") 1)
 (func $at (param $i i32) (result i64) local.get $i i32.const 3 i32.shl i64.load)
 (func (export "verify") (result i32)
  (local $i i32) (local $r i32) (local $count i64)
  (local $a i64) (local $b i64) (local $c i64) (local $delta i64)
  (local $rad i64) (local $imag i64) (local $expect i64) (local $sign i64) (local $seen i64) (local $floor i64)
  i32.const 0 call $at i64.const 1 i64.ne if i32.const -1 return end
  i32.const 1 call $at i64.const 1 i64.lt_s
  i32.const 1 call $at i64.const 2 i64.gt_s i32.or if i32.const -1 return end
  i32.const 2 call $at i64.const 0 i64.lt_s
  i32.const 2 call $at i64.const 2 i64.gt_s i32.or if i32.const -6 return end
  block $hash_done loop $hash
   local.get $i i32.const 4 i32.ge_u br_if $hash_done
   local.get $i i32.const 18 i32.add call $at
   local.get $i i32.const 22 i32.add call $at i64.ne if i32.const -2 return end
   local.get $i i32.const 1 i32.add local.set $i br $hash
  end end
  i32.const 3 local.set $i
  block $bounds_done loop $bounds
   local.get $i i32.const 6 i32.ge_u br_if $bounds_done
   local.get $i call $at i64.const -1358187913 i64.lt_s
   local.get $i call $at i64.const 1358187913 i64.gt_s i32.or if i32.const -5 return end
   local.get $i i32.const 1 i32.add local.set $i br $bounds
  end end
  i32.const 3 call $at local.set $a
  i32.const 4 call $at local.set $b
  i32.const 5 call $at local.set $c
  local.get $a i64.eqz if i32.const -7 return end
  local.get $a i64.const 0 i64.lt_s if
   i64.const 0 local.get $a i64.sub local.set $a
   i64.const 0 local.get $b i64.sub local.set $b
   i64.const 0 local.get $c i64.sub local.set $c
  end
  local.get $b local.get $b i64.mul
  i64.const 4 local.get $a i64.mul local.get $c i64.mul i64.sub local.set $delta
  local.get $delta local.set $rad
  local.get $delta i64.const 0 i64.lt_s if
   i64.const 0 local.get $delta i64.sub local.set $rad i64.const 1 local.set $imag
  end
  i32.const 26 call $at local.tee $floor i64.const 0 i64.lt_s
  local.get $floor i64.const 3037000499 i64.gt_s i32.or if i32.const -8 return end
  local.get $floor local.get $floor i64.mul local.get $rad i64.gt_s
  local.get $rad local.get $floor i64.const 1 i64.add i64.div_u
  local.get $floor i64.const 1 i64.add i64.ge_u i32.or if i32.const -8 return end
  i64.const 2 local.set $expect
  local.get $delta i64.eqz if i64.const 1 local.set $expect end
  local.get $delta i64.const 0 i64.lt_s i32.const 1 call $at i64.const 1 i64.eq i32.and
  if i64.const 0 local.set $expect end
  i32.const 2 call $at local.tee $count local.get $expect i64.ne if i32.const -6 return end
  i32.const 0 local.set $i
  block $roots_done loop $roots
   local.get $i i64.extend_i32_u local.get $count i64.ge_u br_if $roots_done
   local.get $i i32.const 6 i32.mul i32.const 6 i32.add local.set $r
   local.get $r call $at i64.const 0 local.get $b i64.sub i64.ne
   local.get $r i32.const 2 i32.add call $at local.get $rad i64.ne i32.or
   local.get $r i32.const 3 i32.add call $at i64.const 2 local.get $a i64.mul i64.ne i32.or
   local.get $r i32.const 4 i32.add call $at local.get $imag i64.ne i32.or
   if i32.const -4 return end
   local.get $r i32.const 1 i32.add call $at local.set $sign
   local.get $delta i64.eqz if
    local.get $sign i64.eqz i32.eqz
    local.get $r i32.const 5 i32.add call $at i64.const 2 i64.ne i32.or if i32.const -4 return end
   else
    local.get $sign i64.const -1 i64.eq local.get $sign i64.const 1 i64.eq i32.or i32.eqz
    local.get $r i32.const 5 i32.add call $at i64.const 1 i64.ne i32.or if i32.const -4 return end
    local.get $i i32.eqz if local.get $sign local.set $seen
    else local.get $sign local.get $seen i64.eq if i32.const -3 return end end
   end
   local.get $i i32.const 1 i32.add local.set $i br $roots
  end end
  i32.const 1
 )
)'''

ERRORS = {-1: 'unsupported_wire_or_domain', -2: 'certificate_model_mismatch',
          -3: 'duplicate_root', -4: 'invalid_root_or_multiplicity',
          -5: 'coefficient_bound_exceeded', -6: 'incomplete_or_extra_roots',
          -7: 'zero_leading_coefficient', -8: 'invalid_square_root_witness'}
FIELDS = ('p', 'sign', 'radicand', 'denominator', 'imaginary', 'multiplicity')
MAX_PRECOMPILED_WASM_BYTES = 1024 * 1024
MAX_SERIALIZED_WASM_BYTES = 16 * 1024 * 1024


def _digest_bytes(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
        raise PathError(f'{label} must be lowercase SHA-256 hex')
    return bytes.fromhex(value)


def _early(status, reason, model_sha256, domain):
    return {'status': status, 'reason': reason, 'model_sha256': model_sha256,
            'domain': domain, 'wasm_executed': False, 'checker': None,
            'not_proven': ['Forth/CPN source compilation correctness', 'Bitcoin transaction execution', 'privacy']}, (2 if status == 'unsupported' else 1)


def verify_quadratic_wasm(model, roots, *, expected_model_sha256, certificate_model_sha256,
                          checker_sha256=None, wasm_binary=None, wasm_serialized=None,
                          serialized_sha256=None):
    """Verify complete canonical radical roots in R or C using WASM.

    ``model`` must be independent of the certificate and contain original
    integer coefficients [a,b,c] and domain. Negative a is sign-normalized
    in WASM; coefficients are never reduced by their gcd. If a precompiled
    binary is supplied, its expected SHA-256 is mandatory. The caller is
    responsible for independently approving that digest. The binary is never
    compiled from WAT on this path. An optional native serialized module is
    loaded without recompilation only after its expected digest is checked.
    Serialized Wasmtime modules contain native code: loading an untrusted
    module is unsafe, and an in-package self-declared hash is not approval.
    The caller must independently trust and approve the serialized digest.
    The portable and serialized digests are checked independently; their
    correspondence depends on a trusted build, not on this verifier.
    """
    approved = _digest_bytes(expected_model_sha256, 'approved model digest')
    cert_digest = _digest_bytes(certificate_model_sha256, 'certificate model digest')
    if not isinstance(model, dict):
        raise PathError('source-bound quadratic model must be a mapping')
    if typed_model_digest(model) != expected_model_sha256:
        return _early('rejected', 'approved_model_mismatch', expected_model_sha256, model.get('domain'))
    domain = model.get('domain')
    domain_code = {'real': 1, 'complex': 2}.get(domain) if isinstance(domain, str) else None
    if domain_code is None:
        return _early('unsupported', 'unsupported_domain', expected_model_sha256, domain)
    coefficients = model.get('coefficients')
    if not isinstance(coefficients, (list, tuple)) or len(coefficients) != 3 or any(type(c) is not int for c in coefficients):
        return _early('unsupported', 'integer_coefficients_required', expected_model_sha256, domain)
    if any(not -(1 << 63) <= c < (1 << 63) for c in coefficients):
        return _early('unsupported', 'coefficient_wire_bound_exceeded', expected_model_sha256, domain)
    if not isinstance(roots, list) or len(roots) > 2:
        return _early('rejected', 'incomplete_or_extra_roots', expected_model_sha256, domain)
    wire = bytearray(27 * 8)
    def put(index, value):
        struct.pack_into('<q', wire, index * 8, value)
    for index, value in enumerate((1, domain_code, len(roots), *coefficients)):
        put(index, value)
    a, b, c = coefficients
    # The host provides only a witness. WASM independently verifies both
    # floor inequalities before the report may use its square classification.
    floor = isqrt(abs(b*b - 4*a*c)) if all(abs(v) <= COEFFICIENT_LIMIT for v in coefficients) else 0
    put(26, floor)
    for index, root in enumerate(roots):
        if not isinstance(root, dict) or set(root) != set(FIELDS):
            return _early('rejected', 'invalid_root_encoding', expected_model_sha256, domain)
        for offset, field in enumerate(FIELDS):
            value = root[field]
            if type(value) is not int or not -(1 << 63) <= value < (1 << 63):
                return _early('rejected', 'invalid_root_encoding', expected_model_sha256, domain)
            put(6 + index * 6 + offset, value)
    wire[18*8:22*8], wire[22*8:26*8] = approved, cert_digest
    try:
        import wasmtime
    except ImportError as error:
        raise ImportError('install Python WASM dependency: pip install -r tools/requirements-linear-wasm.txt') from error
    if wasm_serialized is None and serialized_sha256 is not None:
        raise PathError('serialized checker digest requires a serialized WASM module')
    if wasm_serialized is not None and wasm_binary is None:
        raise PathError('serialized WASM checker requires the portable WASM binary and digest')
    if wasm_binary is None:
        binary = bytes(wasmtime.wat2wasm(WAT))
    else:
        if not isinstance(wasm_binary, bytes) or not 0 < len(wasm_binary) <= MAX_PRECOMPILED_WASM_BYTES:
            raise PathError('precompiled WASM checker must be bounded nonempty bytes')
        if checker_sha256 is None:
            raise PathError('precompiled WASM checker requires an expected checker digest')
        binary = wasm_binary
    digest = sha256(binary).hexdigest()
    if checker_sha256 is not None:
        _digest_bytes(checker_sha256, 'checker digest')
        if checker_sha256 != digest:
            raise PathError('locally approved WASM checker digest differs')
    native_digest = None
    if wasm_serialized is not None:
        if not isinstance(wasm_serialized, bytes) or not 0 < len(wasm_serialized) <= MAX_SERIALIZED_WASM_BYTES:
            raise PathError('serialized WASM checker must be bounded nonempty bytes')
        if serialized_sha256 is None:
            raise PathError('serialized WASM checker requires an independently approved digest')
        _digest_bytes(serialized_sha256, 'serialized checker digest')
        native_digest = sha256(wasm_serialized).hexdigest()
        if native_digest != serialized_sha256:
            raise PathError('approved serialized WASM checker digest differs')
    config = wasmtime.Config()
    config.consume_fuel = True
    engine = wasmtime.Engine(config)
    try:
        module = (wasmtime.Module(engine, binary) if wasm_serialized is None
                  else wasmtime.Module.deserialize(engine, wasm_serialized))
    except wasmtime.WasmtimeError as error:
        raise PathError(f'WASM checker cannot be loaded: {error}') from error
    if module.imports:
        raise PathError('quadratic checker unexpectedly imports host capabilities')
    store = wasmtime.Store(engine)
    store.set_fuel(1_000_000)
    try:
        instance = wasmtime.Instance(store, module, [])
        instance.exports(store)['memory'].write(store, wire, 0)
        code = instance.exports(store)['verify'](store)
    except (wasmtime.Trap, wasmtime.WasmtimeError) as error:
        raise PathError(f'WASM checker trapped or exhausted its budget: {error}') from error
    status = 'verified' if code == 1 else 'unsupported' if code in (-1, -5, -7) else 'rejected'
    return {'status': status, 'wasm_code': code, 'reason': None if code == 1 else ERRORS.get(code, 'unknown_wasm_result'),
            'model_sha256': expected_model_sha256, 'domain': domain, 'wasm_executed': True,
            'radicand_floor_sqrt': floor if code == 1 else None,
            'radicand_is_square': (floor * floor == abs(b*b - 4*a*c)) if code == 1 else None,
            'checker': {'backend': 'wasmtime', 'version': version('wasmtime'), 'wasm_sha256': digest,
                        'wat_sha256': sha256(WAT.encode()).hexdigest() if wasm_binary is None else None,
                        'binary_origin': ('serialized_native' if wasm_serialized is not None else
                                          'embedded_wat' if wasm_binary is None else 'precompiled'),
                        'serialized_sha256': native_digest,
                        'portable_serialized_correspondence': ('requires independently trusted build'
                                                               if wasm_serialized is not None else None),
                        'host_imports': 0, 'memory_pages': 1},
            'scope': 'exact complete roots of the supplied source-bound integer polynomial in R or C',
            'limits': {'coefficient_abs_max': COEFFICIENT_LIMIT, 'degree': 2, 'root_encoding': 'canonical unsimplified radicals'},
            'not_proven': ['Forth/CPN source compilation correctness', 'Bitcoin transaction execution', 'privacy']}, 0 if code == 1 else 2 if status == 'unsupported' else 1
