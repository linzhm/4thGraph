"""Opt-in local regtest signed-Zone update with host-injected test services."""
from base64 import b64decode, b64encode
from contextlib import contextmanager
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
import fcntl
from hashlib import sha256
from ipaddress import IPv4Address
import json
from pathlib import Path
import secrets
import sqlite3
from time import monotonic

from bsv_offchain_resolution import _records_root, check_archive
from bsv_signed_overlay_client import ERRORS, _call, _ref, reconcile
from bsv_zone_io import decode
from bsv_signed_zone_store import ArchiveRef
from yns_offchain_wire import (SignedZoneTimeError, canonical, parse_policy, verify_authorization,
                               verify_signed_zone)

CONTRACT = {'durable_idempotency': True, 'exclusive_scope_writer': True}


class PreviewStale(ValueError):
    """A known preview was rejected before its publication was enqueued."""


class DemoZoneUpdater:
    """Local test sidecar, not a remote import protocol or identity system."""
    def __init__(self, *, source, mirror, source_origin, mirror_origin, send, wasm, signer,
                 outbox, agent_key, authorization, time_low, time_high, lock_path):
        self.source, self.mirror, self.send, self.wasm = source, mirror, send, wasm
        self.source_origin, self.mirror_origin = source_origin, mirror_origin
        self.signer, self.outbox, self.agent_key = signer, outbox, agent_key
        self.authorization = deepcopy(authorization)
        self.time = {'time_low': time_low, 'time_high': time_high}
        self.lock_path = Path(lock_path)
        self.head = source.authority
        other = mirror.authority
        if (self.head.domain != 'pay.mo' or self.head.policy_value is None
                or (other.domain, other.context, other.target, other.height, other.policy_value, other.owner_hash160)
                != (self.head.domain, self.head.context, self.head.target, self.head.height,
                    self.head.policy_value, self.head.owner_hash160)):
            raise ValueError('source and mirror require the same approved pay.mo authority and view')
        self.scope = verify_authorization(self.head.policy_value, self.head.context,
                                          self.head.owner_hash160, self.authorization)['scope']
        self.previews = {}

    @contextmanager
    def _lock(self):
        with self.lock_path.open('a+b') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def _read(self, origin):
        inventory, _ = _call(self.send, origin, self.head, 'inventory')
        reference = _ref(inventory['reference'], self.head)
        if reference.scope != self.scope:
            raise ValueError('source scope differs from approved authority')
        response, _ = _call(self.send, origin, self.head, 'archive',
                            digest=reference.object_digest, size=reference.size)
        raw = b64decode(response['archive'], validate=True)
        if len(raw) != reference.size or sha256(raw).hexdigest() != reference.object_digest:
            raise ValueError('source archive does not match its reference')
        archive = decode(raw)
        checked = check_archive(self.wasm, self.head, **archive, **self.time)
        if (checked['scope'], checked['sequence'], checked['snapshot_digest']) != (
                reference.scope, reference.sequence, reference.snapshot_digest):
            raise ValueError('source archive does not match verified reference')
        return reference, raw, archive, checked

    def _authorize(self, scope, intent):
        head = self.head
        grant = verify_authorization(head.policy_value, head.context, head.owner_hash160, intent['authorization'])
        approved = verify_authorization(head.policy_value, head.context, head.owner_hash160, self.authorization)
        return (scope == self.scope == grant['scope'] == approved['scope']
                and grant['authorization_digest'] == approved['authorization_digest']
                and intent['context'] == head.context and intent['policy_value'] == head.policy_value
                and intent['owner_hash160'] == head.owner_hash160)

    def _verify_at(self, scope, intent, archive, time):
        checked = check_archive(self.wasm, self.head, **archive, **time)
        body = archive['snapshot']['body']
        return (scope == checked['scope'] == self.scope and archive['authorization'] == intent['authorization']
                and archive['records'] == intent['records'] and checked['zone_root'] == intent['zone_root']
                and all(body[key] == intent[key] for key in ('not_before', 'not_after', 'ttl')))

    def _verify(self, scope, intent, archive):
        return self._verify_at(scope, intent, archive, self.time)

    def _sign(self, scope, publication_id, intent):
        if not self._authorize(scope, intent):
            raise ValueError('publication is not for the approved authority')
        return self.signer.prepare(intent['policy_value'], intent['context'], intent['owner_hash160'],
            intent['authorization'], publication_id=publication_id, zone_root=intent['zone_root'],
            not_before=intent['not_before'], not_after=intent['not_after'], ttl=intent['ttl'],
            agent_key=self.agent_key, baseline={key: intent['baseline'][key]
                for key in ('scope', 'sequence', 'snapshot_digest')}, **self.time)

    def _signer_head(self):
        """Authenticate local signed head; actual allocation remains transactional."""
        with closing(self.signer._connect()) as db:
            row = db.execute('SELECT sequence,publication_id,snapshot FROM signed_zone_publications '
                             'WHERE scope=? ORDER BY sequence DESC LIMIT 1', (bytes.fromhex(self.scope),)).fetchone()
        if row is None:
            return 0, None, None
        sequence, publication_id, raw = row
        snapshot = json.loads(raw)
        if canonical(snapshot) != raw:
            raise ValueError('signer head is corrupt')
        start = snapshot['body']['not_before']
        checked = verify_signed_zone(self.head.policy_value, self.head.context, self.head.owner_hash160,
                                     self.authorization, snapshot, kind='A', time_low=start, time_high=start)
        if checked['scope'] != self.scope or checked['sequence'] != sequence:
            raise ValueError('signer head differs from its stored scope or sequence')
        return sequence, checked['snapshot_digest'], publication_id.hex()

    def _sources(self):
        source, _, archive, _ = self._read(self.source_origin)
        mirror, _, _, _ = self._read(self.mirror_origin)
        if mirror.sequence > source.sequence:
            raise ValueError('mirror has a newer snapshot; synchronize source and preview again')
        if mirror.sequence == source.sequence and mirror.snapshot_digest != source.snapshot_digest:
            raise ValueError('source and mirror conflict at the same sequence')
        return source, mirror, archive

    def _require_signer_head(self, reference, publication_id=None):
        sequence, digest, operation = self._signer_head()
        if (sequence, digest) == (reference.sequence, reference.snapshot_digest):
            return
        # A partially completed operation may already have a durable signature;
        # SnapshotSigner.prepare verifies its immutable ID and intent on retry.
        if publication_id is not None and operation == publication_id and sequence == reference.sequence + 1:
            return
        raise ValueError('signer head differs from the approved source baseline')

    def preview(self, value):
        try:
            if type(value) is not str or str(IPv4Address(value)) != value:
                raise ValueError('expected a canonical IPv4 address')
        except ValueError as error:
            raise ValueError('expected a canonical IPv4 address') from error
        with self._lock():
            reference, mirror, archive = self._sources()
            self._require_signer_head(reference)
            records = deepcopy(archive['records'])
            rows = [row for row in records if row.get('key') == {'relative': 'api', 'kind': 'A'}]
            if len(rows) != 1 or type(rows[0].get('value')) is not str:
                raise ValueError('demo requires exactly one existing api A record')
            old_value = rows[0]['value']
            rows[0]['value'] = value
            root = _records_root(self.wasm, self.head.domain, records, parse_policy(self.head.policy_value))
            body = archive['snapshot']['body']
            intent = {'authorization': archive['authorization'], 'records': records, 'zone_root': root,
                      'not_before': body['not_before'], 'not_after': body['not_after'], 'ttl': body['ttl'],
                      'context': self.head.context, 'policy_value': self.head.policy_value,
                      'owner_hash160': self.head.owner_hash160}
            if not self._authorize(self.scope, intent):
                raise ValueError('source authorization differs from approved demo authorization')
            now = monotonic()
            self.previews = {k: v for k, v in self.previews.items() if v['expires'] > now}
            if len(self.previews) >= 32:
                raise ValueError('too many unconfirmed previews')
            publication_id = secrets.token_hex(16)
            self.previews[publication_id] = {'intent': deepcopy(intent), 'baseline': asdict(reference),
                                             'expires': now + 900}
            return {'status': 'preview', 'publication_id': publication_id, 'old_value': old_value,
                    'new_value': value, 'records': deepcopy(records),
                    'baseline_digest': reference.object_digest, 'zone_root': root,
                    'scope': self.scope, 'control_outpoint': self.head.control_outpoint,
                    'target': self.head.target, 'height': self.head.height,
                    'source': self.source_origin, 'mirror': self.mirror_origin,
                    'mirror_sequence': mirror.sequence,
                    'not_before': body['not_before'], 'not_after': body['not_after'], 'ttl': body['ttl']}

    def confirm(self, publication_id):
        if type(publication_id) is not str:
            raise ValueError('publication ID required')
        with self._lock():
            try:
                intent, saved = self.outbox._load(self.scope, publication_id)
            except KeyError:
                preview = self.previews.get(publication_id)
                if preview is None:
                    raise ValueError('preview expired or unavailable; preview again')
                if 'stale_reason' in preview:
                    raise PreviewStale(preview['stale_reason'])
                if preview['expires'] <= monotonic():
                    preview['stale_reason'] = 'preview expired before it was enqueued'
                    raise PreviewStale(preview['stale_reason'])
                # A verified changed source before enqueue is a determinate
                # rejection. Network failures and later failures are not.
                current, _, _, _ = self._read(self.source_origin)
                if asdict(current) != preview['baseline']:
                    preview['stale_reason'] = 'source changed since preview; preview again'
                    raise PreviewStale(preview['stale_reason'])
                current, _, _ = self._sources()
                self._require_signer_head(current)
                if asdict(current) != preview['baseline']:
                    preview['stale_reason'] = 'source changed since preview; preview again'
                    raise PreviewStale(preview['stale_reason'])
                baseline = preview['baseline'] | {'source': self.source_origin}
                self.outbox.enqueue(self.scope, publication_id, preview['intent'], [self.source_origin],
                                    authorize=self._authorize, baseline=baseline)
                intent, saved = self.outbox._load(self.scope, publication_id)
            baseline = intent.get('baseline')
            if type(baseline) is not dict or baseline.get('source') != self.source_origin:
                raise ValueError('publication lacks its approved source baseline')
            baseline_ref = ArchiveRef(**{k: v for k, v in baseline.items() if k != 'source'})
            current, _, _ = self._sources()
            if saved is None:
                if current != baseline_ref:
                    raise ValueError('source changed before signing; publication remains blocked')
                self._require_signer_head(baseline_ref, publication_id)
            elif current != baseline_ref and current.object_digest != sha256(saved).hexdigest():
                raise ValueError('source changed before delivery; publication remains pending')
            raw = self.outbox.prepare(self.scope, publication_id, signer_contract=CONTRACT,
                                      authorize=self._authorize, sign=self._sign, verify=self._verify)
            def send(destination, payload):
                if destination != self.source_origin:
                    raise ValueError('unapproved publication destination')
                return self.source.run('import', {'archive': b64encode(payload).decode('ascii'),
                                                  'baseline': json.loads(baseline_ref.encode())})
            def receipt(destination, result, digest, size):
                ref, observed, _, _ = self._read(destination)
                return (destination == self.source_origin and result['reference']['object_digest'] == digest
                        and ref.object_digest == digest and ref.size == size and observed == raw)
            delivery = self.outbox.deliver(self.scope, publication_id, self.source_origin, authorize=self._authorize,
                                           verify=self._verify, send=send, verify_receipt=receipt)
            if delivery != 'delivered':
                raise ValueError('publication has a historical supersession; review source before proceeding')
            ref, _, _, checked = self._read(self.source_origin)
            if ref.object_digest != sha256(raw).hexdigest():
                raise ValueError('source no longer serves the published archive')
            # Local linearization point after source readback. It is not an
            # atomic snapshot of the remote source or a future guarantee.
            if self.outbox.read_supersession(self.scope, publication_id, self.source_origin) is not None:
                raise ValueError('publication has a historical supersession; review source before proceeding')
            self.previews.pop(publication_id, None)
            return {'status': 'published', 'publication_id': publication_id, 'sequence': checked['sequence'],
                    'scope': self.scope, 'source': self.source_origin, 'reference': json.loads(ref.encode()),
                    'source_readback': 'selected_view_before_local_supersession_check',
                    'supersession_check': 'none_at_local_check'}

    def list_operations(self, cursor=None, limit=20):
        """List this fixed scope's durable operations and volatile previews."""
        with self._lock():
            result = self.outbox.list_scope(self.scope, cursor=cursor, limit=limit)
            previews = []
            if cursor is None:
                now = monotonic()
                for publication_id, preview in self.previews.items():
                    try:
                        self.outbox.status(self.scope, publication_id)
                    except KeyError:
                        state = ('preview_stale' if 'stale_reason' in preview or preview['expires'] <= now
                                 else 'preview')
                        previews.append({'publication_id': publication_id, 'state': state,
                                         'expires_in': max(0, int(preview['expires'] - now))})
            return {'status': 'ok', 'scope': self.scope, 'target': self.head.target,
                    'height': self.head.height, 'items': result['items'],
                    'next_cursor': result['next_cursor'], 'previews': previews,
                    'preview_storage': 'worker_memory_only'}

    def inspect_operation(self, publication_id):
        """Read exact persisted intent and distinguish source status from history."""
        with self._lock():
            try:
                operation = self.outbox.operation(self.scope, publication_id)
            except KeyError:
                preview = self.previews.get(publication_id)
                if preview is None:
                    raise ValueError('operation and volatile preview are unavailable')
                stale = 'stale_reason' in preview or preview['expires'] <= monotonic()
                return {'status': 'preview_stale' if stale else 'preview',
                        'publication_id': publication_id, 'scope': self.scope,
                        'intent': deepcopy(preview['intent']), 'baseline': deepcopy(preview['baseline']),
                        'expires_in': max(0, int(preview['expires'] - monotonic())),
                        'preview_storage': 'worker_memory_only'}
            intent = self.outbox.read_intent(self.scope, publication_id)
            if not self._authorize(self.scope, intent):
                raise ValueError('stored operation does not match approved authority')
            baseline = intent.get('baseline')
            if type(baseline) is not dict or baseline.get('source') != self.source_origin:
                raise ValueError('stored operation lacks approved source baseline')
            baseline_ref = ArchiveRef(**{k: v for k, v in baseline.items() if k != 'source'})
            if (baseline_ref.scope, baseline_ref.domain, baseline_ref.target, baseline_ref.height) != (
                    self.scope, self.head.domain, self.head.target, self.head.height):
                raise ValueError('stored baseline does not match approved authority and view')
            raw = self.outbox.read_archive(self.scope, publication_id)
            archive_time = 'not_prepared'
            if raw is not None:
                archive = decode(raw)
                start = archive['snapshot']['body']['not_before']
                if not self._verify_at(self.scope, intent, archive, {'time_low': start, 'time_high': start}):
                    raise ValueError('stored archive does not match approved operation')
                try:
                    self._verify(self.scope, intent, archive)
                    archive_time = 'valid'
                except SignedZoneTimeError as error:
                    archive_time = error.status
            digest = None if raw is None else sha256(raw).hexdigest()
            historical = self.outbox.read_supersession(self.scope, publication_id, self.source_origin)
            try:
                source, observed, _, _ = self._read(self.source_origin)
            except ERRORS:
                source_check = 'unavailable'
            else:
                if raw is not None and source.object_digest == digest and observed == raw:
                    source_check = ('matches_archive_historical_supersession' if historical is not None
                                    else 'matches_archive')
                elif source == baseline_ref:
                    source_check = 'matches_baseline'
                else:
                    source_check = 'different'
            result = {'status': 'operation', 'publication_id': publication_id, 'scope': self.scope,
                      'state': operation['state'], 'intent': intent, 'archive_digest': digest,
                      'destinations': operation['destinations'], 'source_check': source_check,
                      'historical_supersession': historical is not None,
                      'archive_time': archive_time, 'target': self.head.target, 'height': self.head.height}
            if operation['state'] == 'abandoned':
                saved = self.outbox.status(self.scope, publication_id)['fence_receipt']
                try:
                    observed = self.signer.lookup_fence(intent['policy_value'], intent['context'],
                        intent['owner_hash160'], intent['authorization'], publication_id=publication_id,
                        agent_key=self.agent_key)
                except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                    result['fence_status'] = 'unavailable'
                else:
                    if (type(saved) is not dict or type(observed) is not dict or observed != saved
                            or observed.get('scope') != self.scope
                            or observed.get('publication_id') != publication_id):
                        result['fence_status'] = 'mismatch'
                    else:
                        result['fence_status'] = 'verified'
                        result['signed_sequence'] = observed['signed_sequence']
            return result

    def cancel(self, publication_id):
        """Fence a persisted unfinished operation using the injected test signer."""
        with self._lock():
            def authenticate(scope, intent):
                if not self._authorize(scope, intent):
                    return False
                baseline = intent.get('baseline')
                if type(baseline) is not dict or baseline.get('source') != self.source_origin:
                    return False
                reference = ArchiveRef(**{k: v for k, v in baseline.items() if k != 'source'})
                return (reference.scope, reference.domain, reference.target, reference.height) == (
                    self.scope, self.head.domain, self.head.target, self.head.height)
            def fence(scope, operation, intent):
                return self.signer.fence(intent['policy_value'], intent['context'], intent['owner_hash160'],
                                         intent['authorization'], publication_id=operation, agent_key=self.agent_key)
            def verify_fence(scope, operation, intent, receipt):
                checked = self.signer.lookup_fence(intent['policy_value'], intent['context'], intent['owner_hash160'],
                                                   intent['authorization'], publication_id=operation,
                                                   agent_key=self.agent_key)
                return checked == receipt and checked['scope'] == self.scope and checked['publication_id'] == operation
            receipt = self.outbox.cancel(self.scope, publication_id, authenticate=authenticate,
                                         fence=fence, verify_fence=verify_fence)
            # An already-abandoned outbox returns its historical receipt
            # without rechecking signer state. Revalidate on every response.
            intent = self.outbox.read_intent(self.scope, publication_id)
            try:
                confirmed = verify_fence(self.scope, publication_id, intent, receipt)
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
                raise ValueError('unable to confirm signer fence') from error
            if not confirmed:
                raise ValueError('unable to confirm signer fence')
            return {'status': 'abandoned', 'publication_id': publication_id,
                    'signed_sequence': receipt['signed_sequence']}

    def reconcile(self):
        with self._lock():
            expected, _, _, _ = self._read(self.source_origin)
            result = reconcile(self.mirror, self.send, self.source_origin)
            if result['status'] not in ('accepted', 'duplicate'):
                raise ValueError('mirror did not accept the source archive: ' + result['status'])
            actual, _, _, _ = self._read(self.mirror_origin)
            if actual.object_digest != expected.object_digest:
                raise ValueError('mirror does not serve the expected archive')
            return {'status': result['status'], 'sequence': actual.sequence, 'mirror': self.mirror_origin,
                    'reference': json.loads(actual.encode())}
