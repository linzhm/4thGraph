"""Fixed K=2^40 V2 experiment: source-bound Script and host root reference.

This is not a general solver or an independent big-number verifier. The
existing Wasmtime checker has a smaller wire/range; its limitations remain.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.workflow.complex_quadratic import describe
from fourthgraph.workflow.formula_constraints import _digest, check as check_formulas
from fourthgraph.workflow.gaussian_certificate import verify as verify_wasm
from fourthgraph.workflow.path_verify import PathError, _json, _read

K = 1 << 40
COEFFICIENT_LIMIT = 1 << 120
ROOT_LIMIT = K
EXPECTED = {'A': [[1, 0], [0, 0], [K*K, 0]],
            'B': [[1, 0], [-1, -K], [0, K]]}


def _pair(item):
    if not isinstance(item, list) or len(item) != 2 or any(type(n) is not int for n in item):
        raise ValueError('roots require exact integer real/imaginary pairs')
    if any(abs(n) > ROOT_LIMIT for n in item):
        raise OverflowError('root component exceeds fixed profile')
    return tuple(item)


def _mul(a, b):
    return (a[0]*b[0] - a[1]*b[1], a[0]*b[1] + a[1]*b[0])


def verify_host_reference(model, certificate, expected_model):
    """Check fixed-profile Vieta and intersection using Python integers only.

    The untrusted certificates are indexed by rule ID; each root list and
    result intersection are canonicalized. This is host reference evidence,
    not an independently isolated Wasm proof.
    """
    base = {'backend': 'host_reference_not_independent', 'domain': model.get('domain')}
    if _digest(model) != expected_model or not isinstance(certificate, dict) or certificate.get('model_sha256') != expected_model:
        return {'status': 'rejected', 'reason': 'model_digest_mismatch', **base}, 1
    if model.get('domain') not in ('complex', 'real') or model.get('variable') != 'z':
        return {'status': 'unsupported', 'reason': 'unsupported_domain_or_variable', **base}, 2
    if certificate.get('schema') != '4thgraph.gaussian-roots/1' or set(certificate) != {'schema','model_sha256','rules','intersection'}:
        return {'status': 'rejected', 'reason': 'certificate_shape', **base}, 1
    model_rules = model.get('rules')
    if not isinstance(model_rules,list) or len(model_rules) != 2:
        return {'status': 'unsupported', 'reason': 'requires_two_fixed_rules', **base}, 2
    by_model = {r.get('name'): r for r in model_rules if isinstance(r,dict)}
    if set(by_model) != {'A','B'} or any(by_model[name].get('coefficients') != EXPECTED[name] for name in ('A','B')):
        return {'status': 'unsupported', 'reason': 'requires_fixed_wide_coefficients', **base}, 2
    supplied = certificate.get('rules')
    if not isinstance(supplied,list) or len(supplied) != 2:
        return {'status': 'rejected', 'reason': 'missing_rules', **base}, 1
    by_name = {}
    for rule in supplied:
        if not isinstance(rule,dict) or set(rule) != {'name','roots'} or rule['name'] not in ('A','B') or rule['name'] in by_name:
            return {'status': 'rejected', 'reason': 'duplicate_or_unknown_rule', **base}, 1
        by_name[rule['name']] = rule['roots']
    if set(by_name) != {'A','B'}:
        return {'status': 'rejected', 'reason': 'missing_rules', **base}, 1
    roots_by_name = {}
    try:
        for name in ('A','B'):
            roots = by_name[name]
            if not isinstance(roots,list) or len(roots) != 2:
                return {'status': 'rejected', 'reason': 'missing_roots', **base}, 1
            left,right = map(_pair,roots)
            if left == right:
                return {'status': 'rejected', 'reason': 'duplicate_root', **base}, 1
            coeff = EXPECTED[name]
            if (left[0]+right[0],left[1]+right[1]) != (-coeff[1][0], -coeff[1][1]) or _mul(left,right) != tuple(coeff[2]):
                return {'status': 'rejected', 'reason': 'vieta_mismatch', **base}, 1
            roots_by_name[name] = sorted((left,right),reverse=True)
        claimed = certificate['intersection']
        if not isinstance(claimed,list):
            return {'status': 'rejected', 'reason': 'intersection_shape', **base}, 1
        claim = list(map(_pair,claimed))
        if len(set(claim)) != len(claim):
            return {'status': 'rejected', 'reason': 'duplicate_intersection', **base}, 1
    except OverflowError as error:
        return {'status': 'unsupported', 'reason': str(error), **base}, 2
    except (ValueError,TypeError) as error:
        return {'status': 'rejected', 'reason': str(error), **base}, 1
    common = set(roots_by_name['A']) & set(roots_by_name['B'])
    if model['domain'] == 'real':
        common = {z for z in common if z[1] == 0}
    if sorted(claim) != sorted(common):
        return {'status': 'rejected', 'reason': 'intersection_mismatch', **base}, 1
    return {'status': 'host_reference_valid', 'model_sha256': expected_model,
            'normalized': {'rules': [{'name': n, 'roots': [list(z) for z in roots_by_name[n]]} for n in ('A','B')],
                           'intersection': [list(z) for z in sorted(common,reverse=True)]},
            'scope': 'Python exact-integer reference checks Vieta over C then intersects/filters; not independent WASM proof',
            **base}, 0


def _chain_probes(source, values):
    from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
    from fourthgraph.bsv.chain_gang import validate_at_heights
    from fourthgraph.bsv.differential import is_chain_gang_script_rejection
    from fourthgraph.bsv.script import asm, encode_num, push
    from fourthgraph.bsv.transaction import Input, Output, Transaction
    engine=chain_metadata()
    if engine.get('commit') != CONTEXT_PIN:
        raise PathError('chain-gang does not match the required pin')
    witness=b''.join(push(encode_num(values[name])) for name in ('z_re','z_im'))
    rows=[]
    for index, rule in enumerate(source['rules']):
        script=bytes.fromhex(rule['predicate_script_hex'])
        parent=Transaction((Input(bytes([index+1])*32,0),),(Output(10000,script),))
        tx=Transaction((Input(parent.txid_wire(),0,witness),),(Output(9000,asm('OP_1')),))
        try:
            validate_at_heights(tx,(parent,),spend_height=4,activation_height=2,utxo_heights=(3,))
            status='passed'
        except ValueError as error:
            if not is_chain_gang_script_rejection(error):
                raise
            status='rejected'
        rows.append({'transition':rule['transition'],'status':status,'script_hex':script.hex(),
                     'script_sha256':sha256(script).hexdigest(),'locking_script_bytes':len(script),
                     'parent_hex':parent.serialize().hex(),'spend_hex':tx.serialize().hex()})
    return {'engine':engine,'probes':rows,
            'scope':'four separate synthetic arithmetic diagnostic locks; no joint CPN transaction, authorization, or on-chain range guards'}


def run(spec_path, certificate, candidate_path, *, expected_model, domain='complex', gforth=None):
    """Run the real compiled predicates plus explicitly separate references."""
    source, model, _, warnings = describe(spec_path,domain,coefficient_limit=COEFFICIENT_LIMIT)
    digest=_digest(model)
    if digest != expected_model:
        return {'status':'rejected','stage':'model_approval','reason':'independently expected model digest differs',
                'host_reference':None,'independent_wasm':{'status':'not_run'},'transaction':None},1
    host, host_code=verify_host_reference(model,certificate,digest)
    if host_code:
        return {'status':host['status'],'stage':'host_reference','host_reference':host,'independent_wasm':{'status':'not_run'}},host_code
    try:
        wasm, wasm_code=verify_wasm(model,certificate,digest)
    except PathError as error:
        if 'must be a signed 64-bit integer' not in str(error):
            raise
        independent={'status':'unsupported','reason':str(error),'wasm_executed':False}
    else:
        independent={'status':wasm['status'],'reason':wasm.get('reason'),'wasm_code':wasm.get('wasm_code'),
                     'wasm_executed': 'checker' in wasm}
        if wasm_code == 0:
            raise PathError('unexpected wide result from legacy WASM checker')
        if wasm['status'] != 'unsupported':
            raise PathError('legacy WASM checker rejected host-valid roots for an unexpected reason')
    raw=_json(_read(candidate_path,1024*1024))
    if not isinstance(raw,dict) or set(raw)!={'values'} or not isinstance(raw['values'],dict):
        raise PathError('candidate must contain values')
    values=raw['values']
    if set(values)!={'z_re','z_im'} or any(type(v) is not int or abs(v)>K for v in values.values()):
        return {'status':'unsupported','stage':'candidate','reason':'candidate encoding/bounds','host_reference':host,'independent_wasm':independent},2
    if domain=='real' and values['z_im']!=0:
        return {'status':'rejected','stage':'domain','reason':'imaginary component is nonzero','host_reference':host,'independent_wasm':independent},1
    script,code=check_formulas(spec_path,candidate_path)
    if script['model_sha256'] != _digest(source):
        raise PathError('source model changed during script evaluation')
    from fourthgraph.workflow.wide_forth import evaluate as evaluate_forth_reference
    reference=evaluate_forth_reference(values['z_re'],values['z_im'],gforth=gforth)
    residuals=[r['residual'] for r in script['results']]
    if [r['residual'] for r in reference['results']]!=residuals:
        raise PathError('double-cell Forth reference differs from compiled Script residuals')
    chain=_chain_probes(source,values)
    if [r['status']=='passed' for r in chain['probes']] != [r['accepted'] for r in script['results']]:
        raise PathError('chain-gang diagnostic outcomes differ from compiled Script evaluator')
    after,after_model,_,_=describe(spec_path,domain,coefficient_limit=COEFFICIENT_LIMIT)
    if _digest(after)!=_digest(source) or _digest(after_model)!=digest:
        raise PathError('source model changed during wide experiment')
    return {'status':script['status'],'model':model,'model_sha256':digest,'warnings':warnings,
            'candidate':values,'script':script,'forth_reference':reference,'chain_gang':chain,
            'host_reference':host,'independent_wasm':independent,
            'limits':{'component_abs_max':K,'coefficient_abs_max':COEFFICIENT_LIMIT,
                      'independent_wasm_max_abs':1000,'new_general_solver':False},
            'scope':'fixed K=2^40 offline experiment; separate component locks are not a linked CPN transaction'},code


def main(argv=None):
    parser=argparse.ArgumentParser(prog='4thgraph cpn evaluate-complex-wide', description=__doc__)
    parser.add_argument('spec',type=Path)
    parser.add_argument('certificate',type=Path)
    parser.add_argument('candidate',type=Path)
    parser.add_argument('--domain',choices=('complex','real'),required=True)
    parser.add_argument('--expected-model-sha256',required=True,help='independently approved source-bound model SHA-256')
    parser.add_argument('--gforth',help='local Gforth executable')
    args=parser.parse_args(argv)
    try:
        cert=_json(_read(args.certificate,1024*1024))
        report,code=run(args.spec,cert,args.candidate,expected_model=args.expected_model_sha256,
                        domain=args.domain,gforth=args.gforth)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,ImportError) as error:
        report,code={'status':'error','reason':str(error)},2
    print(json.dumps(report,indent=2,sort_keys=True))
    return code
