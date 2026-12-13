"""Connect a host's authenticated MessageBox delivery to direct Overlay recovery."""

from hashlib import sha256
from pathlib import Path
import sqlite3

from bsv_direct_lookup import MAX_SPEND_CLAIMS, direct_query, direct_signed_authority, direct_verify, local_delegation_provenance
from bsv_direct_overlay_recovery import recover_direct_overlay
from bsv_ordinary_overlay_route import verify_ordinary_route
from bsv_overlay_node_approval import read_overlay_approval
from bsv_peer_chain_event import DirectChainEventVerifier
from bsv_peer_event_inbox import PeerEventInbox, direct_peer_scope
from bsv_signed_overlay_backend import MAX_CONFIG_BYTES, SignedOverlayBackend
from bsv_signed_overlay_client import ERRORS
from bsv_signed_zone_discovery import configured_origins
from bsv_zone_io import decode, json_bytes, read_bounded


_PAGE = MAX_SPEND_CLAIMS // 2
_RETRYABLE = (*ERRORS, sqlite3.Error)


class PeerOverlayRecovery:
    """Process one bounded mailbox batch and one durable inbox page per tick.

    The embedding host authenticates MessageBox deliveries and supplies the
    archive and reply transports. The Overlay approval file and route sources
    come from local configuration. Keep the ordinary recovery timer running
    even when the host receives no peer notices.
    """

    def __init__(self, config_path, stage_path, approval_path, db_path, wasm, *,
                 identity, peers, checkout, send, origins):
        self.config, self.stage, self.approval, self.database = (
            Path(path).resolve() for path in (config_path, stage_path, approval_path, db_path))
        if len({self.config, self.stage, self.approval, self.database}) != 4:
            raise ValueError("peer recovery paths must be distinct")
        self.checkout = Path(checkout).resolve(strict=True)
        self.wasm, self.identity, self.peers = wasm, identity, tuple(peers)
        self.send, self.origins = send, configured_origins(origins)
        self._received = {}
        self._cursor = None
        self._spend_cache = None
        self._scope = self._chain_scope(self._active())

    def _active(self):
        return decode(read_bounded(self.config, MAX_CONFIG_BYTES))

    def _chain_scope(self, active):
        label, _ = direct_query(active["name"], active["kind"])
        if "zone_store" in active:
            label = ".".join(active["name"].split(".")[-2:])
        elif "signed_record" in active or "delegation" in active["payload"]:
            raise ValueError("receiver requires an ordinary or managed signed direct Overlay")
        return direct_peer_scope(active, label)

    def _inbox(self, active, view):
        if self._chain_scope(active) != self._scope:
            raise ValueError("the committed Overlay changed the receiver's configured namespace or topic")
        verifier = DirectChainEventVerifier({**active, "view": view, "fourthgraph": self.checkout})
        return PeerEventInbox(self.database, self.wasm, scope=self._scope, identity=self.identity,
                              peers=self.peers, verifier=verifier)

    def receive(self, raw, *, authenticated_sender, acknowledge):
        """Durably stage one SDK-authenticated message before acknowledging transport."""
        active = self._active()
        inbox = self._inbox(active, active["view"])
        result = inbox.stage(raw, authenticated_sender=authenticated_sender)
        self._track_message(result)
        acknowledge()
        return result

    def receive_message(self, raw, *, authenticated_sender, acknowledge):
        """Dispatch a reference or receipt, acknowledging only after durable storage."""
        active = self._active()
        inbox = self._inbox(active, active["view"])
        result = inbox.receive_message(raw, authenticated_sender=authenticated_sender)
        if result["status"] == "staged":
            self._track_message(result)
        acknowledge()
        return result

    def _track_message(self, result):
        key = result["sender"], result["message_id"]
        if key not in self._received and len(self._received) >= _PAGE:
            raise ValueError("process the staged mailbox page before acknowledging further messages")
        self._received[key] = None

    def approved_inbox(self):
        """Open the scoped outbox under the host's current independent approval."""
        active = self._active()
        view, generation = self._approval()
        if view is None:
            raise ValueError("no current local view for publishing chain events")
        inbox = self._inbox(active, view)
        if self._approval() != (view, generation):
            raise ValueError("local view changed while opening the outbox")
        return inbox

    def _approval(self):
        try:
            return read_overlay_approval(self.approval)
        except _RETRYABLE:
            return None, None

    def _outpoint(self, active):
        if "zone_store" in active:
            return SignedOverlayBackend(active, self.config.parent).authority.context["outpoint"]
        return verify_ordinary_route(active, checkout=self.checkout, wasm=self.wasm)

    def _spends(self, active, inbox, keys):
        claims = set()
        for key in keys:
            confirmation = inbox.pending_confirmation(*key)
            if confirmation is not None and inbox.verifier.may_confirm(confirmation[1]):
                claims.add(confirmation)
        if not claims:
            return {}
        pins = local_delegation_provenance(active["payload"])
        cache_key = sha256(json_bytes(active)).digest(), frozenset(claims), pins
        if self._spend_cache is not None and self._spend_cache[0] == cache_key:
            return self._spend_cache[1]

        chain = {field: active[field] for field in ("profile", "chain", "rules", "root_outpoint", "view")}
        verified = direct_verify(self.wasm, {**chain, "fourthgraph": self.checkout},
                                 active["name"], active["kind"], active["payload"], spend_claims=sorted(claims),
                                 compact_provenance=pins)
        edges = verified.pop("lease_spends", None)
        if edges is None:
            return {}
        if "zone_store" in active:
            direct_signed_authority(verified)
        elif verified["status"] not in {"record", "record_absent"}:
            return {}
        spends = {(edge["txid"], edge["block_hash"]): edge for edge in edges}
        self._spend_cache = cache_key, spends
        return spends

    def _recover(self, approval):
        view, generation = approval
        if view is None:
            return None
        if self._approval() != approval:
            return {"status": "approval_changed"}
        return recover_direct_overlay(self.config, self.stage, view, send=self.send,
                                      origins=self.origins, approval_generation=generation,
                                      checkout=self.checkout, wasm=self.wasm)

    def run(self, *, fetch, reply, poll_routes=False):
        """Apply pending events under the locally approved view and wake one recovery attempt."""
        active = self._active()
        approval = self._approval()
        view, _ = approval
        recovery = self._recover(approval) if poll_routes else None
        inbox = self._inbox(active, active["view"] if view is None else view)
        pending = [(row["sender"], row["message_id"]) for row in inbox.pending(_PAGE, after=self._cursor)]
        self._cursor = pending[-1] if len(pending) == _PAGE else None
        keys = dict.fromkeys((*self._received, *pending))
        self._received.clear()

        notifications, should_recover = [], False
        same_view = view == active["view"]
        outpoint, spends = None, None
        for sender, message_id in keys:
            item = {"sender": sender, "message_id": message_id, "status": "pending"}
            notifications.append(item)
            try:
                receipt = inbox.application_receipt(sender, message_id)
                if receipt is not None:
                    item["status"] = "historical"
                elif view is not None:
                    position = None
                    if same_view:
                        if spends is None:
                            spends = self._spends(active, inbox, keys)
                        edge = spends.get(inbox.pending_confirmation(sender, message_id))
                        if edge is None:
                            continue
                        if self._approval() != approval:
                            item["reason"] = "approval changed before historical event admission"
                            continue
                        spent_outpoint, position = edge["spent_outpoint"], edge["position"]
                    else:
                        if outpoint is None:
                            outpoint = self._outpoint(active)
                        spent_outpoint = outpoint
                    receipt, admitted = inbox.apply_observation(
                        sender, message_id, fetch=lambda digest, size: fetch(sender, digest, size),
                        spent_outpoint=spent_outpoint, position=position)
                    item["status"] = "admitted" if admitted else "historical"
                    should_recover = should_recover or (admitted and not same_view)
                if receipt is not None:
                    reply(sender, receipt)
            except _RETRYABLE as error:
                item["reason"] = str(error)[:256]

        if should_recover and not poll_routes:
            recovery = self._recover(approval)
        return {"notifications": notifications, "recovery": recovery}
