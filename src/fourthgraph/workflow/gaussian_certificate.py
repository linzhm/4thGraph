"""Independently verify exact, bounded root certificates for monic quadratics.

The caller recompiles the authoritative source and CPN and approves its model
digest. Python matches unique certificate rule names to the source model and
serializes the wire format; the import-free WASM module checks the digest,
Vieta equations, distinctness, domain and complete intersection. WASM trusts
the host's name-to-row mapping; it does not search for or generate roots.
"""
import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import re
import struct

from fourthgraph.workflow.formula_constraints import _digest
from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.logical_cpn import CPNError
from fourthgraph.workflow.path_verify import PathError, _json, _read
from fourthgraph.workflow.semantic_cpn import SemanticError

CERT_SCHEMA = '4thgraph.gaussian-roots/1'
MODEL_SCHEMA = '4thgraph.gaussian-quadratic/1'

# Memory uses little-endian signed i64 cells: header [version, domain, rules,
# claimed intersection size], two six-cell coefficient rows (a,b,c complex),
# two four-cell root rows, two two-cell claimed intersection entries, then the
# independently expected and certificate model hashes. Roots and coefficients
# are bounded to 1000 before any multiplication, so every operation is exact.
WAT = r'''(module
 (memory (export "memory") 1)
 (func $at (param $i i32) (result i64)
   local.get $i i32.const 3 i32.shl i64.load)
 (func $eqroot (param $p i32) (param $q i32) (result i32)
   local.get $p call $at local.get $q call $at i64.eq
   local.get $p i32.const 1 i32.add call $at
   local.get $q i32.const 1 i32.add call $at i64.eq i32.and)
 (func $contains (param $base i32) (param $count i32) (param $point i32) (result i32)
   (local $j i32)
   block $done
     loop $next
       local.get $j local.get $count i32.ge_u br_if $done
       local.get $point local.get $base local.get $j i32.const 2 i32.mul i32.add
       call $eqroot if i32.const 1 return end
       local.get $j i32.const 1 i32.add local.set $j
       br $next
     end
   end
   i32.const 0)
 (func (export "verify") (result i32)
   (local $n i32) (local $count i32) (local $i i32) (local $j i32)
   (local $c i32) (local $r i32) (local $p i32) (local $eligible i32)
   (local $ar i64) (local $ai i64) (local $br i64) (local $bi i64)
   i32.const 0 call $at i64.const 1 i64.ne if i32.const -1 return end
   i32.const 1 call $at i64.const 1 i64.lt_s
   i32.const 1 call $at i64.const 2 i64.gt_s i32.or if i32.const -1 return end
   i32.const 2 call $at i64.const 1 i64.lt_s
   i32.const 2 call $at i64.const 2 i64.gt_s i32.or if i32.const -1 return end
   i32.const 3 call $at i64.const 0 i64.lt_s
   i32.const 3 call $at i64.const 2 i64.gt_s i32.or if i32.const -1 return end
   i32.const 2 call $at i32.wrap_i64 local.set $n
   i32.const 3 call $at i32.wrap_i64 local.set $count
   block $hash_done loop $hash
     local.get $i i32.const 4 i32.ge_u br_if $hash_done
     local.get $i i32.const 28 i32.add call $at
     local.get $i i32.const 32 i32.add call $at i64.ne if i32.const -2 return end
     local.get $i i32.const 1 i32.add local.set $i br $hash
   end end
   i32.const 0 local.set $i
   block $rules_done loop $rules
     local.get $i local.get $n i32.ge_u br_if $rules_done
     local.get $i i32.const 6 i32.mul i32.const 4 i32.add local.set $c
     local.get $i i32.const 4 i32.mul i32.const 16 i32.add local.set $r
     local.get $c call $at i64.const 1 i64.ne
     local.get $c i32.const 1 i32.add call $at i64.const 0 i64.ne i32.or
     if i32.const -7 return end
     i32.const 2 local.set $j
     block $coeff_done loop $coeff
       local.get $j i32.const 6 i32.ge_u br_if $coeff_done
       local.get $c local.get $j i32.add call $at i64.const -1000 i64.lt_s
       local.get $c local.get $j i32.add call $at i64.const 1000 i64.gt_s i32.or
       if i32.const -5 return end
       local.get $j i32.const 1 i32.add local.set $j br $coeff
     end end
     i32.const 0 local.set $j
     block $roots_done loop $roots
       local.get $j i32.const 4 i32.ge_u br_if $roots_done
       local.get $r local.get $j i32.add call $at i64.const -1000 i64.lt_s
       local.get $r local.get $j i32.add call $at i64.const 1000 i64.gt_s i32.or
       if i32.const -5 return end
       local.get $j i32.const 1 i32.add local.set $j br $roots
     end end
     local.get $r call $at local.set $ar
     local.get $r i32.const 1 i32.add call $at local.set $ai
     local.get $r i32.const 2 i32.add call $at local.set $br
     local.get $r i32.const 3 i32.add call $at local.set $bi
     local.get $r local.get $r i32.const 2 i32.add call $eqroot
     if
       ;; Distinguish an unsupported mathematical double root from a forged
       ;; duplicate in a polynomial with distinct roots: discriminant b²-4c.
       local.get $c i32.const 2 i32.add call $at local.set $ar
       local.get $c i32.const 3 i32.add call $at local.set $ai
       local.get $ar local.get $ar i64.mul local.get $ai local.get $ai i64.mul i64.sub
       local.get $c i32.const 4 i32.add call $at i64.const 4 i64.mul i64.eq
       local.get $ar local.get $ai i64.mul i64.const 2 i64.mul
       local.get $c i32.const 5 i32.add call $at i64.const 4 i64.mul i64.eq i32.and
       if i32.const -7 return else i32.const -3 return end
     end
     local.get $ar local.get $br i64.add local.get $c i32.const 2 i32.add call $at i64.add i64.eqz i32.eqz
     local.get $ai local.get $bi i64.add local.get $c i32.const 3 i32.add call $at i64.add i64.eqz i32.eqz i32.or
     if i32.const -4 return end
     local.get $ar local.get $br i64.mul local.get $ai local.get $bi i64.mul i64.sub
     local.get $c i32.const 4 i32.add call $at i64.ne
     local.get $ar local.get $bi i64.mul local.get $ai local.get $br i64.mul i64.add
     local.get $c i32.const 5 i32.add call $at i64.ne i32.or
     if i32.const -4 return end
     local.get $i i32.const 1 i32.add local.set $i br $rules
   end end
   ;; Every advertised root must be in the requested domain and every rule.
   i32.const 0 local.set $i
   block $claims_done loop $claims
     local.get $i local.get $count i32.ge_u br_if $claims_done
     local.get $i i32.const 2 i32.mul i32.const 24 i32.add local.set $p
     local.get $p call $at i64.const -1000 i64.lt_s
     local.get $p call $at i64.const 1000 i64.gt_s i32.or
     local.get $p i32.const 1 i32.add call $at i64.const -1000 i64.lt_s i32.or
     local.get $p i32.const 1 i32.add call $at i64.const 1000 i64.gt_s i32.or
     if i32.const -5 return end
     i32.const 1 call $at i64.const 2 i64.eq
     local.get $p i32.const 1 i32.add call $at i64.const 0 i64.ne i32.and
     if i32.const -6 return end
     local.get $i i32.const 1 i32.eq
     if i32.const 24 local.get $p call $eqroot if i32.const -3 return end end
     i32.const 0 local.set $j
     block $claim_rules_done loop $claim_rules
       local.get $j local.get $n i32.ge_u br_if $claim_rules_done
       local.get $j i32.const 4 i32.mul i32.const 16 i32.add i32.const 2 local.get $p call $contains
       i32.eqz if i32.const -6 return end
       local.get $j i32.const 1 i32.add local.set $j br $claim_rules
     end end
     local.get $i i32.const 1 i32.add local.set $i br $claims
   end end
   ;; Conversely, each eligible root of the first rule in all other rules
   ;; must appear in the claimed intersection.
   i32.const 0 local.set $i
   block $candidates_done loop $candidates
     local.get $i i32.const 2 i32.ge_u br_if $candidates_done
     local.get $i i32.const 2 i32.mul i32.const 16 i32.add local.set $p
     i32.const 1 local.set $eligible
     i32.const 1 call $at i64.const 2 i64.eq
     local.get $p i32.const 1 i32.add call $at i64.const 0 i64.ne i32.and
     if i32.const 0 local.set $eligible end
     local.get $n i32.const 2 i32.eq
     if i32.const 20 i32.const 2 local.get $p call $contains i32.eqz
       if i32.const 0 local.set $eligible end end
     local.get $eligible
     if i32.const 24 local.get $count local.get $p call $contains i32.eqz
       if i32.const -6 return end end
     local.get $i i32.const 1 i32.add local.set $i br $candidates
   end end
   i32.const 1)
)'''

ERRORS = {-1: 'unsupported_wire_or_profile', -2: 'certificate_model_mismatch',
          -3: 'duplicate_root', -4: 'vieta_mismatch', -5: 'integer_component_bound_exceeded',
          -6: 'intersection_or_domain_mismatch', -7: 'unsupported_nonmonic_or_repeated_root'}


def _digest_bytes(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
        raise PathError(f'{label} must be lowercase SHA-256 hex')
    return bytes.fromhex(value)


def _int(value, label):
    if type(value) is not int or not -(1 << 63) <= value < (1 << 63):
        raise PathError(f'{label} must be a signed 64-bit integer')
    return value


def _pair(pair, label):
    if not isinstance(pair, list) or len(pair) != 2:
        raise PathError(f'{label} must contain exact real and imaginary integers')
    return [_int(component, label) for component in pair]


def _encode(model, certificate, approved):
    if not isinstance(model, dict) or model.get('schema') != MODEL_SCHEMA:
        raise PathError('unsupported quadratic model schema')
    if not isinstance(certificate, dict) or set(certificate) != {'schema', 'model_sha256', 'rules', 'intersection'}:
        raise PathError('invalid quadratic root certificate fields')
    if certificate['schema'] != CERT_SCHEMA:
        raise PathError('unsupported quadratic root certificate schema')
    domain = {'complex': 1, 'real': 2}.get(model.get('domain'))
    rules, certified = model.get('rules'), certificate['rules']
    if domain is None or model.get('variable') != 'z' or not isinstance(rules, list) or not 1 <= len(rules) <= 2:
        raise PathError('profile requires one shared z, one or two rules and an explicit real or complex domain')
    if not isinstance(certified, list) or len(certified) != len(rules):
        raise PathError('certificate rule count differs from the source-bound model')
    intersection = certificate['intersection']
    if not isinstance(intersection, list) or len(intersection) > 2:
        raise PathError('intersection must contain zero to two complex integer pairs')
    data = bytearray(36 * 8)
    def put(index, value):
        struct.pack_into('<q', data, index * 8, _int(value, 'wire cell'))
    for index, value in enumerate((1, domain, len(rules), len(intersection))):
        put(index, value)
    # Rule identifiers select proofs, rather than their submission position.
    # Reject duplicate or unknown names before serializing; the existing WASM
    # still checks every aligned equation, root and intersection independently.
    by_name = {}
    for proof in certified:
        if not isinstance(proof, dict) or set(proof) != {'name', 'roots'}:
            raise PathError('invalid root certificate')
        name = proof['name']
        if not isinstance(name, str) or not name or name in by_name:
            raise PathError('certificate rule names must be unique nonempty strings')
        by_name[name] = proof
    names = set()
    for rule in rules:
        if not isinstance(rule, dict):
            raise PathError('invalid source-bound rule')
        name = rule.get('name')
        if not isinstance(name, str) or not name or name in names:
            raise PathError('source-bound rule names must be unique nonempty strings')
        names.add(name)
    if names != set(by_name):
        raise PathError('certificate rule names must match the source-bound model')
    for index, rule in enumerate(rules):
        proof = by_name[rule['name']]
        coefficients, roots = rule.get('coefficients'), proof['roots']
        if not isinstance(coefficients, list) or len(coefficients) != 3:
            raise PathError('quadratic coefficients require three complex pairs')
        if not isinstance(roots, list) or len(roots) != 2:
            raise PathError('each quadratic certificate requires exactly two complex roots')
        for col, pair in enumerate(coefficients):
            for part, value in enumerate(_pair(pair, 'coefficient')):
                put(4 + index * 6 + col * 2 + part, value)
        for col, pair in enumerate(roots):
            for part, value in enumerate(_pair(pair, 'root')):
                put(16 + index * 4 + col * 2 + part, value)
    for index, pair in enumerate(intersection):
        for part, value in enumerate(_pair(pair, 'intersection root')):
            put(24 + index * 2 + part, value)
    data[28*8:32*8] = approved
    data[32*8:36*8] = _digest_bytes(certificate['model_sha256'], 'certificate model digest')
    return data


def verify(model, certificate, expected_model, *, checker_sha256=None):
    approved = _digest_bytes(expected_model, 'independently approved model digest')
    if _digest(model) != expected_model:
        raise PathError('compiled Forth/CPN instance differs from independently approved model digest')
    data = _encode(model, certificate, approved)
    try:
        import wasmtime
    except ImportError as error:
        raise PathError('install Python WASM dependency: pip install -r tools/requirements-linear-wasm.txt') from error
    binary = bytes(wasmtime.wat2wasm(WAT))
    digest = sha256(binary).hexdigest()
    if checker_sha256 is not None:
        _digest_bytes(checker_sha256, 'checker digest')
        if checker_sha256 != digest:
            raise PathError('locally approved WASM checker digest differs')
    config = wasmtime.Config()
    config.consume_fuel = True
    engine = wasmtime.Engine(config)
    module = wasmtime.Module(engine, binary)
    if module.imports:
        raise PathError('checker module unexpectedly imports host capabilities')
    store = wasmtime.Store(engine)
    store.set_fuel(1_000_000)
    try:
        instance = wasmtime.Instance(store, module, [])
        instance.exports(store)['memory'].write(store, data, 0)
        code = instance.exports(store)['verify'](store)
    except (wasmtime.Trap, wasmtime.WasmtimeError) as error:
        raise PathError(f'WASM checker trapped or exhausted its budget: {error}') from error
    status = 'verified' if code == 1 else 'unsupported' if code in (-5, -7) else 'rejected'
    # Canonicalization is a presentation operation performed ONLY after the
    # independent checker accepts the certificate. Descending lexicographic
    # order preserves the established [i, -i] result for the original fixture.
    # Never deduplicate: the WASM must reject duplicate/omitted root claims.
    normalized = None
    if code == 1:
        ordered_rules = sorted(certificate['rules'], key=lambda proof: proof['name'])
        normalized = {'rules': [{'name': proof['name'], 'roots': sorted(proof['roots'], reverse=True)}
                                for proof in ordered_rules],
                      'intersection': sorted(certificate['intersection'], reverse=True)}
    return {'status': status, 'wasm_code': code, 'reason': None if code == 1 else ERRORS.get(code, 'unknown_wasm_result'),
            'model_sha256': expected_model, 'domain': model['domain'],
            'intersection': normalized['intersection'] if normalized is not None else None,
            'normalized_result': normalized,
            'checker': {'backend': 'wasmtime', 'version': version('wasmtime'),
                        'wasm_sha256': digest, 'wat_sha256': sha256(WAT.encode()).hexdigest(),
                        'host_imports': 0, 'memory_pages': 1},
            'scope': 'exact factorization establishes all C roots; intersection is filtered to requested C or R',
            'limits': {'rules': '1..2', 'degree': 2, 'leading_coefficient': [1, 0],
                       'complex_component_abs_max': 1000, 'roots_per_rule': 'two distinct Gaussian integers'},
            'not_proven': ['bounded witness-domain completeness', 'Bitcoin consensus or transaction execution',
                           'signed model approval', 'privacy']}, 0 if code == 1 else 2 if status == 'unsupported' else 1


def main(argv=None):
    from fourthgraph.workflow.complex_quadratic import describe

    parser = argparse.ArgumentParser(prog='4thgraph cpn verify-complex-quadratic', description=__doc__)
    parser.add_argument('spec', type=Path, help='independently selected Forth/CPN instance')
    parser.add_argument('certificate', type=Path, help='untrusted complete complex root lists and intersection')
    parser.add_argument('--domain', choices=('complex', 'real'), required=True)
    parser.add_argument('--expected-model-sha256', required=True, help='independently approved compiled model digest')
    parser.add_argument('--checker-sha256', help='optional approved WASM checker digest')
    args = parser.parse_args(argv)
    try:
        source, model, _, warnings = describe(args.spec, args.domain)
        raw = _read(args.certificate, 1024 * 1024)
        certificate = _json(raw)
        report, code = verify(model, certificate, args.expected_model_sha256, checker_sha256=args.checker_sha256)
        report.update(source_model_sha256=_digest(source), certificate_sha256=sha256(raw).hexdigest(),
                      wiring_warnings=warnings)
    except (PathError, CPNError, SemanticError, CompileError, OSError, ImportError, ValueError,
            TypeError, KeyError, UnicodeError, RuntimeError) as error:
        report, code = {'status': 'error', 'reason': str(error), 'domain': args.domain}, 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return code
