"""Rebuild fixed synthetic Lease transactions with the current project ABI.

Only public fixture keys are used. No chain confirmation is established.
"""
import argparse
from dataclasses import replace
from hashlib import new, sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'src'))
from fourthgraph.bsv import transaction as tx
from fourthgraph.bsv.native_payments import p2pk_lock
from fourthgraph.bsv.script import push
from fourthgraph.bsv.spend_validation import validate_spend
from fourthgraph.workflow.project_contract import ContractError, ProjectContract
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
FIXTURE = Path(__file__).with_name("fixtures") / "lease-transactions.json"
FIXTURE_SHA256 = "8f786453899db35adb07e36c4757be564fed69accbbae14f5307c80119a0a6cd"


def key(scalar):
    private = ec.derive_private_key(scalar, ec.SECP256K1())
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)
    return private, public, new('ripemd160', sha256(public).digest()).digest()


def sign(private, digest):
    der = private.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True))
    r, s = utils.decode_dss_signature(der)
    return utils.encode_dss_signature(r, min(s, ORDER - s)) + b'\x41'


def checked_json(path, digest):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError('synthetic transaction fixture differs from its pinned digest')
    return json.loads(raw)


def reject(operation, statuses):
    try:
        operation()
    except ContractError as error:
        if error.status not in statuses:
            raise
    else:
        raise ValueError(f'expected one of {statuses}')


def replay(manifest, digest):
    contract = ProjectContract(manifest, digest)
    if contract.package.get('profile') != 'yns-lease-fixture':
        raise ValueError('expected the Lease fixture package')
    expected_sha = '9bd85ad928c0468a4569afc0afe50a847f415decad1e722e24d9cdd67facf606'
    if sha256(contract.template).hexdigest() != expected_sha:
        raise ValueError('Lease template differs from the historical fixture')
    fixture = checked_json(FIXTURE, FIXTURE_SHA256)
    transactions = fixture.get('transactions')
    if (fixture.get('schema') != '4thgraph.namespace-lease-synthetic-transactions/1'
            or not isinstance(transactions, dict) or set(transactions) != {'update', 'transfer', 'renew'}):
        raise ValueError('invalid synthetic Lease transaction fixture')
    expected = {name: tx.Transaction.parse(bytes.fromhex(raw)) for name, raw in transactions.items()}
    owner, buyer, payer = (key(i) for i in (21, 22, 23))
    round_id = sha256(b'YNS isolated control fixture').digest()
    initial_zone = sha256(b'initial Zone').digest()
    template = contract.package['profile'] + '@' + contract.package['template_version']
    params = {'round': round_id.hex(), 'owner': owner[2].hex(), 'zone': initial_zone.hex(),
              'expiry': (210).to_bytes(4, 'little').hex()}
    lock = contract.build_script_pubkey(template, params)
    for expiry in (0, 500_000_000):
        invalid = {**params, 'expiry': expiry.to_bytes(4, 'little').hex()}
        reject(lambda: contract.build_script_pubkey(template, invalid), {'InvalidParameters'})
    reject(lambda: contract.build_script_pubkey(template, {**params, 'zone': '00'}), {'InvalidParameters'})
    reject(lambda: contract.build_script_pubkey(template, {**params, 'extra': ''}), {'InvalidParameters'})
    start = tx.Transaction((tx.Input(b'\x10' * 32, 0),), (tx.Output(17_000, lock),))
    fund = tx.Transaction((tx.Input(b'\x20' * 32, 0),),
                          tuple(tx.Output(20_000, p2pk_lock(payer[1])) for _ in range(3)))
    cases = []
    for action, prev, signer, height in (('update', start, owner, 112),
                                         ('transfer', expected['update'], owner, 113),
                                         ('renew', expected['transfer'], buyer, 114)):
        actual = expected[action]
        unsigned = replace(actual, inputs=tuple(replace(i, script=b'') for i in actual.inputs))
        if contract.recognize(prev, 0)['status'] != 'Match':
            raise ValueError(f'{action}: Lease parent did not match')
        prepared = contract.prepare(prev, unsigned, 0, action, signer[1])
        request = contract.request(prev, unsigned, 0, action, signer[1])
        stale = {**prepared, 'candidate': '00' * 32}
        result = contract.call('build_script_sig', {**request, 'prepared': stale, 'authorizations': []})
        if result.get('status') != 'CandidateMismatch':
            raise ValueError(f'{action}: stale prepared not rejected: {result}')
        reject(lambda: contract.build_script_sig(prev, unsigned, 0, action, signer[1], authorizations=(b'bad',)),
               {'InvalidAuthorization'})
        auth = sign(signer[0], bytes.fromhex(prepared['digest']))
        witness = contract.build_script_sig(prev, unsigned, 0, action, signer[1], authorizations=(auth,))
        if witness != actual.inputs[0].script:
            raise ValueError(f'{action}: Lease witness differs from synthetic fixture')
        parent = fund.outputs[unsigned.inputs[1].vout]
        preimage = tx.preimage_forkid(unsigned, 1, parent.value, parent.script, 0x41)
        funding = push(sign(payer[0], tx.hash256(preimage)))
        assembled = unsigned.with_script(0, witness).with_script(1, funding)
        if assembled.serialize() != actual.serialize():
            raise ValueError(f'{action}: transaction differs from synthetic fixture')
        spend = {'schema': '4thgraph.spend-request/1', 'transaction_hex': assembled.serialize().hex(),
                 'parents': [prev.serialize().hex(), fund.serialize().hex()], 'utxo_heights': [height - 1, 100],
                 'spend_height': height, 'activation_height': 2}
        outcome = validate_spend(spend)
        if outcome['status'] != 'accepted':
            raise ValueError(f'{action}: chain-gang rejected complete input Scripts: {outcome}')
        wrong_private = buyer[0] if action != 'renew' else owner[0]
        wrong_sig = sign(wrong_private, bytes.fromhex(prepared['digest']))
        wrong_witness = contract.build_script_sig(prev, unsigned, 0, action, signer[1], authorizations=(wrong_sig,))
        wrong_signed = assembled.with_script(0, wrong_witness)
        if validate_spend({**spend, 'transaction_hex': wrong_signed.serialize().hex()})['status'] != 'rejected':
            raise ValueError(f'{action}: validly encoded incorrect signature was accepted by Script')
        missing = assembled.with_script(1, b'')
        if validate_spend({**spend, 'transaction_hex': missing.serialize().hex()})['status'] != 'rejected':
            raise ValueError(f'{action}: unsigned funding input was accepted')
        wrong_key = buyer[1] if action != 'renew' else owner[1]
        reject(lambda: contract.prepare(prev, unsigned, 0, action, wrong_key), {'InvalidAuthorization'})
        wrong_output = replace(unsigned.outputs[0], script=unsigned.outputs[0].script + b'\x00')
        changed = replace(unsigned, outputs=(wrong_output, *unsigned.outputs[1:]))
        reject(lambda: contract.prepare(prev, changed, 0, action, signer[1]), {'InvalidSuccessor'})
        cases.append({'name': action, 'txid': assembled.txid(), 'transaction_hex': assembled.serialize().hex(),
                      'parents': spend['parents'], 'utxo_heights': spend['utxo_heights'], 'spend_height': height,
                      'fixture_bytes_match': True, 'chain_gang': outcome['status'],
                      'negative': ['stale_prepared', 'invalid_der', 'wrong_signature', 'unsigned_funding', 'wrong_owner', 'changed_successor']})
    return {'status': 'pass', 'scope': 'synthetic fixture; offline ABI and complete input-Script replay',
            'fixture_sha256': FIXTURE_SHA256, 'template_sha256': expected_sha,
            'signature_boundary': 'ABI checks DER encoding; chain-gang verifies the completed input Script',
            'template_negative': ['zero_expiry', 'timestamp_expiry', 'short_zone', 'extra_parameter'], 'cases': cases}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manifest', required=True, type=Path)
    p.add_argument('--manifest-sha256', required=True)
    a = p.parse_args()
    try:
        result = replay(a.manifest, a.manifest_sha256)
    except (OSError, ValueError, KeyError) as error:
        p.exit(1, f'Lease replay: {error}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
