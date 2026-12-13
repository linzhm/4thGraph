"""Bounded view snapshots from one explicitly trusted BSV node.

This module does not authenticate the node, validate consensus, or prove an
outpoint unspent. The host owns the RPC transport, clock, roots and rules.
"""
from copy import deepcopy
from hashlib import sha256
from threading import Lock, get_ident

from yns_online_policy import OnlinePolicy, OnlinePolicyError, ViewBinding


def _hash(value):
    if type(value) is not str or len(value) != 64:
        raise ValueError('expected a 32-byte lowercase block hash')
    try:
        raw = bytes.fromhex(value)
    except ValueError as error:
        raise ValueError('invalid block hash') from error
    if raw.hex() != value:
        raise ValueError('expected a 32-byte lowercase block hash')
    return value


def _height(value):
    if type(value) is not int or not 0 <= value <= 0xffffffff:
        raise ValueError('invalid block height')
    return value


def _tip(value, readiness):
    if type(value) is not dict:
        raise ValueError('invalid node chain info')
    if readiness is None:
        if type(value.get('initialblockdownload')) is not bool:
            raise ValueError('node must report initial block download status or have host readiness policy')
        ready = not value['initialblockdownload']
    else:
        ready = readiness(deepcopy(value))
        if type(ready) is not bool:
            raise ValueError('host readiness policy must return a boolean')
    if not ready:
        raise ValueError('host does not consider node ready')
    return _hash(value['bestblockhash']), _height(value['blocks'])


def ordered_batch_rpc(send):
    """Adapt a host JSON-RPC transport to ordered batches, rejecting bad IDs.

    The transport receives a JSON-serializable request array and returns the
    decoded JSON response. It owns authentication, timeouts and byte limits.
    JSON-RPC responses can arrive in any order; IDs must be complete and unique.
    """
    if not callable(send):
        raise ValueError('batch transport must be callable')
    def call(requests):
        if type(requests) is not list or not 1 <= len(requests) <= 256:
            raise ValueError('invalid JSON-RPC batch size')
        if any(type(call) is not tuple or not call or type(call[0]) is not str for call in requests):
            raise ValueError('invalid JSON-RPC batch request')
        payload = [{'jsonrpc': '1.0', 'id': index, 'method': method, 'params': list(args)}
                   for index, (method, *args) in enumerate(requests)]
        response = send(payload)
        if type(response) is not list or len(response) != len(payload):
            raise ValueError('invalid JSON-RPC batch response')
        result = [None] * len(payload)
        seen = set()
        for item in response:
            if (type(item) is not dict or type(item.get('id')) is not int
                    or not 0 <= item['id'] < len(payload) or item['id'] in seen
                    or 'error' not in item or item['error'] is not None or 'result' not in item):
                raise ValueError('invalid JSON-RPC batch result or ID')
            seen.add(item['id'])
            result[item['id']] = item['result']
        return result
    return call


class LocalNodeView:
    """One host-approved node view; no RPC is performed on cache hits.

    ``rpc(method, *args)`` returns decoded node data and is host-controlled.
    It must enforce transport authentication, deadlines and response limits.
    If supplied, ``rpc_batch`` must use the same host-approved node and view;
    matching a tip hash alone does not authenticate node-reported counts.
    A failed refresh revokes this adapter's owned generation, without
    revoking a newer approval from another coordinator. A view is valid only as of the
    final node check; the node can be stale or dishonest and a reorg can occur
    immediately afterwards. A host must poll and revoke on missed deadlines.
    """

    def __init__(self, *, policy, rpc, chain_config, checkpoint, max_headers=2048, readiness=None,
                 rpc_batch=None, batch_size=64):
        if not isinstance(policy, OnlinePolicy) or not callable(rpc):
            raise ValueError('host policy and trusted node RPC required')
        if type(chain_config) is not dict or 'view' in chain_config:
            raise ValueError('host chain configuration must omit view')
        if type(checkpoint) is not dict or set(checkpoint) != {'block_hash', 'height'}:
            raise ValueError('independently approved checkpoint required')
        if type(max_headers) is not int or not 0 < max_headers <= 100000:
            raise ValueError('invalid header range limit')
        if readiness is not None and not callable(readiness):
            raise ValueError('readiness must be a host callback')
        if rpc_batch is not None and not callable(rpc_batch):
            raise ValueError('batch RPC must be a host callback')
        if type(batch_size) is not int or not 1 <= batch_size <= 256:
            raise ValueError('invalid batch size')
        initial_generation, approved = policy.ownership_state()
        if approved:
            raise ValueError('node adapter requires an unapproved policy')
        self.policy, self.rpc = policy, rpc
        self.base = deepcopy(chain_config)
        self.checkpoint = {'block_hash': _hash(checkpoint['block_hash']), 'height': _height(checkpoint['height'])}
        self.max_headers = max_headers
        self.readiness = readiness
        self.rpc_batch = rpc_batch
        self.batch_size = batch_size
        self._lock = Lock()
        self._refresh_lock = Lock()
        self._refresh_owner = None
        self._refresh_reentry = False
        self._view = None
        self._owned_generation = initial_generation
        self._needs_reapproval = False
        self._revision = 0

    def _batch(self, calls):
        """Run bounded batches; the trusted transport must match response IDs.

        Each result corresponds to the request at the same index. The host
        callback must reject missing, duplicated, unexpected and error IDs.
        """
        results = []
        for start in range(0, len(calls), self.batch_size):
            part = calls[start:start + self.batch_size]
            result = self.rpc_batch(part)
            if type(result) is not list or len(result) != len(part):
                raise ValueError('invalid node batch response')
            results.extend(result)
        return results

    def _header_responses(self, base_height, height):
        if self.rpc_batch is None:
            for h in range(base_height + 1, height + 1):
                block = _hash(self.rpc('getblockhash', h))
                yield h, block, self.rpc('getblockheader', block, True), self.rpc('getblockheader', block, False)
            return
        heights = list(range(base_height + 1, height + 1))
        hashes = self._batch([('getblockhash', h) for h in heights])
        blocks = [_hash(block) for block in hashes]
        headers = self._batch([call for block in blocks for call in
            (('getblockheader', block, True), ('getblockheader', block, False))])
        for index, (h, block) in enumerate(zip(heights, blocks)):
            yield h, block, headers[2 * index], headers[2 * index + 1]

    def refresh(self, *, reapprove=False, on_revoke=None):
        """Fetch a bounded snapshot, then approve it only if tip is stable.

        Identical view refreshes do not reset its policy age. The host must
        separately re-establish its trust policy before constructing a new
        adapter or explicitly setting ``reapprove``; a responsive
        node can still lag. Only the trusted host may make that decision after
        independently assessing why the view was revoked or expired.
        A supplied ``on_revoke`` callback fences an external publication
        before the adapter requests the headers for a different tip.
        """
        if type(reapprove) is not bool:
            raise ValueError('explicit reapproval must be boolean')
        if on_revoke is not None and not callable(on_revoke):
            raise ValueError('node view revocation must use a host callback')
        if not self._refresh_lock.acquire(blocking=False):
            if self._refresh_owner == get_ident():
                self._refresh_reentry = True
            raise ValueError('node view refresh is busy')
        self._refresh_owner = get_ident()
        self._refresh_reentry = False
        generation = None
        owned = None
        try:
            try:
                generation = self.policy.generation()
                with self._lock:
                    previous = self._view
                    owned = self._owned_generation
                    needs_reapproval = self._needs_reapproval
                if (needs_reapproval or (owned is not None and generation != owned)) and not reapprove:
                    raise ValueError('host must explicitly reapprove after invalidation')
                old_ticket = None
                if previous is not None and not reapprove:
                    root = self.base['root_outpoint']
                    old_ticket, _ = self.policy.begin(ViewBinding(self.base['chain'], root['txid'], root['vout'],
                        self.base['rules'], previous['target'], previous['height']))
                    if old_ticket.generation != generation or self._refresh_reentry:
                        raise ValueError('policy changed during node refresh')
                start = _tip(self.rpc('getblockchaininfo'), self.readiness)
                target, height = start
                previous_deadline = None
                if previous is not None and (previous['target'], previous['height']) != start:
                    if old_ticket is not None:
                        generation, previous_deadline = self.policy.revoke_if_ticket_valid(old_ticket)
                    else:
                        generation = self.policy.revoke_if_generation(generation)
                    owned = generation
                    if self._refresh_reentry:
                        raise ValueError('node view callback reentered refresh')
                    with self._lock:
                        self._view = None
                        self._revision += 1
                    if on_revoke is not None:
                        on_revoke()
                    previous = None
                anchor, base_height = self.checkpoint['block_hash'], self.checkpoint['height']
                if height < base_height or height - base_height > self.max_headers:
                    raise ValueError('node view exceeds approved checkpoint range')
                if _hash(self.rpc('getblockhash', 0)) != _hash(self.base['chain']):
                    raise ValueError('node belongs to another network')
                if _hash(self.rpc('getblockhash', base_height)) != anchor:
                    raise ValueError('approved checkpoint is not on node active chain')
                headers, counts, previous = [], {}, anchor
                for h, block, meta, raw_hex in self._header_responses(base_height, height):
                    if (type(meta) is not dict or meta.get('hash') != block or
                            type(meta.get('height')) is not int or meta['height'] != h or
                            type(meta.get('confirmations')) is not int or meta['confirmations'] <= 0 or
                            type(meta.get('num_tx')) is not int or not 0 < meta['num_tx'] <= 0xffffffff):
                        raise ValueError('invalid node header metadata')
                    if type(raw_hex) is not str or len(raw_hex) != 160:
                        raise ValueError('invalid node header')
                    raw = bytes.fromhex(raw_hex)
                    if len(raw) != 80 or raw.hex() != raw_hex:
                        raise ValueError('expected canonical 80-byte header hex')
                    if sha256(sha256(raw).digest()).digest()[::-1].hex() != block or raw[4:36][::-1].hex() != previous:
                        raise ValueError('node header hash or link mismatch')
                    headers.append(raw.hex())
                    counts[block] = meta['num_tx']
                    previous = block
                if previous != target or _tip(self.rpc('getblockchaininfo'), self.readiness) != start:
                    raise ValueError('node tip changed while building view')
                view = {'checkpoint': deepcopy(self.checkpoint), 'headers': headers,
                        'transaction_counts': counts, 'target': target, 'height': height}
                with self._lock:
                    old_view = self._view
                if old_view is not None and old_view != view:
                    raise ValueError('node changed metadata for the previously accepted tip')
                if self._refresh_reentry:
                    raise ValueError('node view callback reentered refresh')
                if old_view != view or reapprove:
                    root = self.base['root_outpoint']
                    approved = self.policy.approve_if_generation(
                        ViewBinding(self.base['chain'], root['txid'], root['vout'], self.base['rules'], target, height),
                        generation, before_tick=previous_deadline)
                    generation = approved
                    owned = approved
                    if self._refresh_reentry:
                        raise ValueError('node view callback reentered refresh')
                    with self._lock:
                        self._owned_generation, self._view = approved, view
                        self._revision += 1
                else:
                    root = self.base['root_outpoint']
                    ticket, _ = self.policy.begin(ViewBinding(self.base['chain'], root['txid'], root['vout'],
                                                               self.base['rules'], target, height))
                    if self._refresh_reentry:
                        raise ValueError('node view callback reentered refresh')
                    if ticket.generation != generation:
                        raise ValueError('policy changed during node refresh')
                with self._lock:
                    self._needs_reapproval = False
                return {'target': target, 'height': height}
            except BaseException:
                with self._lock:
                    self._view = None
                    self._needs_reapproval = True
                    self._revision += 1
                # Do not revoke a newer view established by another host
                # coordinator while this adapter was fetching or failing.
                try:
                    revoked = self.policy.revoke_if_generation(generation) if generation == owned and owned is not None else owned
                except OnlinePolicyError:
                    revoked = generation
                with self._lock:
                    self._owned_generation = revoked
                raise
        finally:
            self._refresh_owner = None
            self._refresh_lock.release()

    def _current_with_ticket(self):
        with self._lock:
            view, revision, owned = deepcopy(self._view), self._revision, self._owned_generation
        if view is None:
            raise ValueError('no approved node view')
        root = self.base['root_outpoint']
        ticket, _ = self.policy.begin(ViewBinding(self.base['chain'], root['txid'], root['vout'], self.base['rules'],
                                                   view['target'], view['height']))
        if ticket.generation != owned:
            raise ValueError('node view approval was replaced by another coordinator')
        with self._lock:
            if revision != self._revision:
                raise ValueError('node view changed during retrieval')
        return deepcopy(self.base) | {'view': view}, ticket

    def current(self):
        """Describe the approved view without exposing a raw resolver config."""
        config, _ = self._current_with_ticket()
        return {'target': config['view']['target'], 'height': config['view']['height']}

    def approved_snapshot(self):
        """Return a checked view copy, approval generation, tick and remaining age."""
        config, ticket = self._current_with_ticket()
        _, tick, remaining = self.policy.finish_timed(ticket)
        return config['view'], ticket.generation, tick, remaining

    def invalidate(self):
        """Revoke this coordinator's outstanding view after a missed poll."""
        if not self._refresh_lock.acquire(blocking=False):
            raise ValueError('node view refresh is busy')
        try:
            with self._lock:
                generation = self._owned_generation
                self._view = None
                self._needs_reapproval = True
                self._revision += 1
            if generation is not None:
                try:
                    revoked = self.policy.revoke_if_generation(generation)
                except OnlinePolicyError:
                    revoked = None
                with self._lock:
                    self._owned_generation = revoked
        finally:
            self._refresh_lock.release()

    def resolve(self, client, request):
        """Resolve using the host-approved snapshot and same policy object."""
        if client._online_policy is not self.policy:
            raise ValueError('resolver must use this node view policy')
        config, ticket = self._current_with_ticket()
        return client.resolve(request, chain_config=config, _expected_ticket=ticket)
