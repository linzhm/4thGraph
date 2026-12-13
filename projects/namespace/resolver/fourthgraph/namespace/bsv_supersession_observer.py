"""Explicit maintenance-side observations of an outbox destination.

The host must inject authenticated sessions and an independently selected view
and UTC interval. This module does not participate in ordinary resolution.
"""
from base64 import b64decode
from hashlib import sha256
import json

from bsv_offchain_resolution import check_archive
from bsv_signed_overlay_backend import MAX_OVERLAY_ARCHIVE_BYTES
from bsv_signed_overlay_client import _call, _ref
from bsv_zone_io import decode
from yns_offchain_wire import verify_authorization


class SupersessionObserver:
    """Observe a newer Zone at an already approved outbox destination.

    factories maps each approved destination to a host-provided context manager
    factory. Its session.send implements BRC-24; session.attest(destination,
    reference, raw) must authenticate *both* responses and their relationship to
    this origin, reference and exact bytes, returning bounded JSON evidence or
    raising. The host session must enforce wire and decoded response size caps
    before JSON parsing and bounded connection/read deadlines. The limit checked
    below is a decoded archive limit, not a transport resource limit.
    This is a trust boundary: an endpoint's self-report is not an
    authentication implementation, and a local observation is not a portable
    remote signature. `utc` supplies a host-approved (low, high) UTC interval.
    """

    def __init__(self, *, outbox, authority, authorization, wasm, utc, factories):
        if not callable(utc) or type(factories) is not dict or not factories:
            raise ValueError('explicit UTC and authenticated destination factories required')
        if any(type(k) is not str or not k or not callable(v) for k, v in factories.items()):
            raise ValueError('invalid approved destination factory')
        self.outbox, self.authority, self.wasm, self.utc = outbox, authority, wasm, utc
        self.factories = dict(factories)
        self.scope = verify_authorization(authority.policy_value, authority.context,
                                          authority.owner_hash160, authorization)['scope']

    def _old(self, scope, intent, raw):
        head = self.authority
        if (scope != self.scope or intent['context'] != head.context
                or intent['policy_value'] != head.policy_value or intent['owner_hash160'] != head.owner_hash160):
            raise ValueError('original intent is outside the approved authority')
        archive = decode(raw)
        if (archive['authorization'] != intent['authorization'] or archive['records'] != intent['records']):
            raise ValueError('original archive differs from the committed intent')
        body = archive['snapshot']['body']
        if any(body[k] != intent[k] for k in ('not_before', 'not_after', 'ttl')):
            raise ValueError('original snapshot differs from the committed intent')
        start = body['not_before']
        checked = check_archive(self.wasm, head, **archive, time_low=start, time_high=start)
        if checked['scope'] != scope or checked['zone_root'] != intent['zone_root']:
            raise ValueError('original signed head differs from the committed intent')
        return checked

    def observe(self, publication_id):
        """Observe only the persisted operation's approved original target."""
        scope, head = self.scope, self.authority
        intent = self.outbox.read_intent(scope, publication_id)
        baseline = intent.get('baseline')
        if type(baseline) is not dict or baseline.get('source') not in self.factories:
            raise ValueError('original destination is not approved')
        origin = baseline['source']
        if (baseline.get('scope'), baseline.get('domain'), baseline.get('target'), baseline.get('height')) != (
                scope, head.domain, head.target, head.height):
            raise ValueError('original baseline is outside the approved view')
        original = self.outbox.read_archive(scope, publication_id)
        if original is None:
            raise ValueError('original publication has no signed archive')
        self._old(scope, intent, original)
        previous = self.outbox.read_supersession(scope, publication_id, origin)
        if previous is not None:
            return {'status': 'historical_observation', 'verification': previous['verification'],
                    'observation': previous['observation']}
        with self.factories[origin]() as session:
            inventory, inventory_bytes = _call(session.send, origin, head, 'inventory')
            reference = _ref(inventory['reference'], head)
            if reference.scope != scope:
                raise ValueError('target reference differs from approved scope')
            if reference.size > MAX_OVERLAY_ARCHIVE_BYTES:
                raise ValueError('archive exceeds BRC-24 overlay limit')
            reply, archive_bytes = _call(session.send, origin, head, 'archive',
                                          digest=reference.object_digest, size=reference.size)
            if any(type(x) is not int or x < 0 for x in (inventory_bytes, archive_bytes)):
                raise ValueError('invalid transport byte accounting')
            encoded = reply['archive']
            if type(encoded) is not str or len(encoded) > 4 * ((MAX_OVERLAY_ARCHIVE_BYTES + 2)//3):
                raise ValueError('invalid bounded archive encoding')
            raw = b64decode(encoded, validate=True)
            if len(raw) != reference.size or sha256(raw).hexdigest() != reference.object_digest:
                raise ValueError('archive differs from target reference')
            ref = json.loads(reference.encode())
            low, high = self.utc()
            if type(low) is not int or type(high) is not int or not 0 <= low <= high <= 2**53 - 1:
                raise ValueError('invalid host UTC interval')
            receipt = session.attest(origin, ref, raw)
            if type(receipt) is not dict or not receipt:
                raise ValueError('target authentication is unavailable')
            observation = {'destination': origin, 'reference': ref, 'time_low': low,
                           'time_high': high, 'receipt': receipt}
            def verify_new(s, _intent, candidate, obs):
                checked = check_archive(self.wasm, head, **decode(candidate),
                                        time_low=obs['time_low'], time_high=obs['time_high'])
                if s != scope or checked['scope'] != scope:
                    raise ValueError('new archive differs from approved scope')
                return checked
            def authenticate(destination, obs, candidate):
                return (destination == origin and obs == observation and candidate == raw
                        and session.attest(origin, ref, candidate) == receipt)
            result = self.outbox.observe_supersession(scope, publication_id, origin, raw, observation,
                verify_old=self._old, verify_new=verify_new, authenticate_target=authenticate)
        if result['status'] == 'already_observed':
            previous = self.outbox.read_supersession(scope, publication_id, origin)
            if previous is None:
                raise ValueError('committed supersession observation is unavailable')
            return {'status': 'historical_observation', 'verification': previous['verification'],
                    'observation': previous['observation'], 'inventory_bytes': inventory_bytes,
                    'archive_bytes': archive_bytes}
        return result | {'observation': observation, 'inventory_bytes': inventory_bytes,
                         'archive_bytes': archive_bytes}
