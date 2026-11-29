"""Offline check: archived D+A proof and its VK against the newer Forth verifier.

This evaluates a verifier component, not a lifecycle transaction or new proof.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from tx_engine import Context, Script
from fourthgraph.bsv.transaction import blob
from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.verification.bls12381.build import ArithmeticPlan, ForthVerifier
from fourthgraph.verification.bls12381.verifier import Dynamic

ROOT = Path(__file__).resolve().parents[3]
FIXTURE_SHA256 = '416a8b9b3f490ee921d79f00fe24d6b7dc3f10ad251e56acc3a0029d8db094a3'
REFERENCE_VK_SHA256 = '82838b211d67c4a099b7e0f41cfbf30e689623038b92525576f64f5908d851af'
REFERENCE_CONSTRAINTS = 13_787_986


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture', type=Path, required=True)
    args = parser.parse_args()
    raw = args.fixture.read_bytes()
    fixture_sha256 = sha256(raw).hexdigest()
    if fixture_sha256 != FIXTURE_SHA256:
        raise ValueError('fixture SHA-256 differs from the pinned D+A archive')
    archive = json.loads(raw)
    if (archive['verifying_key_sha256'] != REFERENCE_VK_SHA256
            or archive['constraints'] != REFERENCE_CONSTRAINTS):
        raise ValueError('archive VK or relation constraint count differs from the D+A reference')
    engine = chain_metadata()
    if engine['commit'] != CONTEXT_PIN:
        raise ValueError('chain-gang revision differs from pinned engine')
    if archive['curve'] not in ('bls12-381', 'bls12381') or archive['protocol'] != 'groth16' or archive['nPublic'] != 2:
        raise ValueError('unexpected archived proof system or public input count')
    digest = sha256(sha256(bytes.fromhex(archive['statement'])).digest()).digest()
    if digest.hex() != archive['statement_digest']:
        raise ValueError('statement digest mismatch')
    signals = tuple(int(value) for value in archive['public_signals'])
    if signals != (int.from_bytes(digest[:16], 'big'), int.from_bytes(digest[16:], 'big')):
        raise ValueError('public input ordering mismatch')
    keyfields = ('protocol', 'curve', 'nPublic', 'vk_alpha_1', 'vk_beta_2', 'vk_gamma_2', 'vk_delta_2', 'IC')
    key_values = {name: archive[name] for name in keyfields}
    key_values['curve'] = 'bls12381'  # Same curve, normalize the documented spelling.
    key = json.dumps(key_values)
    proof = json.dumps({'protocol': 'groth16', 'curve': 'bls12381',
                        **{name: archive[name] for name in ('pi_a', 'pi_b', 'pi_c')}})
    source = ROOT / 'projects/groth16-bls12-381/forth/verifier.fth'
    if sha256(source.read_bytes()).hexdigest() != '9117b329603338b96be824390c9a9b29246d2a9fe43035d5c83c40b467f36fcb':
        raise ValueError('new verifier Forth source differs from pinned layout')
    plan_path = ROOT / 'projects/spv-token/workspace/fixture-7112c52/upstream-replay-plan.json'
    plan = json.loads(plan_path.read_text())['script_eras']['chronicle']['arithmetic_plan']
    compiler = ForthVerifier(key, source.read_bytes(), source_path=source, entry='verify-proof',
                             witness_layout='projective-cofactor', script_era='chronicle', plan=ArithmeticPlan(**plan))
    config = (Dynamic(128), Dynamic(128))
    lock = compiler.compile(config)
    witness = compiler.witness(signals, proof, sources=config)
    context = Context(script=Script.parse(blob(witness + lock)), tx_version=2)
    if not context.evaluate():
        raise ValueError('independent chain-gang component evaluation failed')
    changed = witness[:-1] + bytes((witness[-1] ^ 1,))
    rejected = Context(script=Script.parse(blob(changed + lock)), tx_version=2)
    try:
        invalid_accepted = rejected.evaluate()
    except (ValueError, RuntimeError):
        invalid_accepted = False
    if invalid_accepted:
        raise ValueError('changed public input unexpectedly accepted')
    print(json.dumps({'fixture_sha256':fixture_sha256, 'reference_vk_sha256':archive['verifying_key_sha256'],
                      'statement_digest':digest.hex(), 'signals':list(map(str,signals)),
                      'lock_bytes':len(lock), 'lock_sha256':sha256(lock).hexdigest(),
                      'witness_bytes':len(witness), 'witness_sha256':sha256(witness).hexdigest(),
                      'layout':'projective-cofactor', 'era':'chronicle', 'normalized_vk_json_sha256':sha256(key.encode()).hexdigest(), 'engine':'chain-gang Context',
                      'engine_version':engine['version'], 'engine_commit':engine['commit'],
                      'changed_public_input':'rejected', 'status':'component_pass'}, sort_keys=True))


if __name__ == '__main__':
    main()
