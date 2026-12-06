"""Replay block inclusion and attributed outpoint status as separate decisions.

Hash and transaction identifiers use Bitcoin wire order. A reviewer must
select the network and pin an already adopted checkpoint (including its
height) and tip independently of the payment packet. This helper verifies
header encoding, hash links and both pins, not proof of work, difficulty,
consensus validity, or best-chain selection. Confirmation depth is relative
to the pinned tip, not a statement about a live network.

The Merkle decision covers the transaction ID, not the existence, amount,
or script of the named output. The proof's leaf count constrains replay
shape; the header does not independently authenticate that count. This
check does not validate a full block's transaction list. Spent/unspent status is an attributed
observation from an independently supplied reviewer source, not inferred
from the inclusion proof. Source and evidence identifiers label that input;
they do not authenticate a sender-provided observation. Missing or
mismatched observations leave status unknown.
"""

from dataclasses import dataclass
from typing import Literal

from fourthgraph.bsv.transaction import Outpoint, hash256


@dataclass(frozen=True)
class ChainPolicy:
    """Trusted reviewer inputs; these must not come from the payment packet."""

    network: str
    checkpoint_height: int
    checkpoint_hash: bytes
    tip_hash: bytes
    min_confirmations: int
    observation_source: str | None = None


@dataclass(frozen=True)
class HeaderSnapshot:
    """Consecutive wire headers from the pinned checkpoint through the tip."""

    network: str
    headers: tuple[bytes, ...]


@dataclass(frozen=True)
class MerkleProof:
    block_hash: bytes
    index: int
    leaf_count: int
    siblings: tuple[bytes, ...]


@dataclass(frozen=True)
class OutpointObservation:
    """Reviewer-supplied observation, not a sender's assertion or UTXO proof."""

    network: str
    tip_hash: bytes
    outpoint: Outpoint
    source: str
    evidence_id: str
    status: Literal["spent", "unspent"]


@dataclass(frozen=True)
class ChainEvidence:
    outpoint: Outpoint
    network: str
    headers: Literal["matched_reviewer_tip", "snapshot_mismatch"]
    adopted_tip: bytes | None
    adopted_tip_height: int | None
    inclusion: Literal["included", "block_not_on_view", "invalid_merkle_proof", "unknown"]
    proof_block: bytes | None
    included_height: int | None
    confirmation: Literal["threshold_met", "insufficient", "unknown"]
    confirmations: int | None
    observed_status: Literal["spent", "unspent", "unknown"]
    observation_scope: Literal[
        "at_adopted_tip", "missing", "tip_unavailable", "source_not_accepted",
        "wrong_network", "wrong_outpoint", "different_tip", "invalid_observation",
    ]
    observation_source: str | None
    observation_evidence_id: str | None


def _hash_id(value: object) -> bool:
    return isinstance(value, bytes) and len(value) == 32


def _matched_snapshot(policy: ChainPolicy, snapshot: HeaderSnapshot) -> tuple[bytes, ...]:
    if snapshot.network != policy.network or not snapshot.headers:
        return ()
    if any(not isinstance(header, bytes) or len(header) != 80 for header in snapshot.headers):
        return ()
    hashes = tuple(hash256(header) for header in snapshot.headers)
    if hashes[0] != policy.checkpoint_hash or hashes[-1] != policy.tip_hash:
        return ()
    if any(header[4:36] != parent for parent, header in zip(hashes, snapshot.headers[1:])):
        return ()
    return hashes


def _merkle_matches(txid: bytes, proof: MerkleProof, root: bytes) -> bool:
    if (
        type(proof.leaf_count) is not int or type(proof.index) is not int
        or not 0 <= proof.index < proof.leaf_count <= 0xFFFFFFFF
        or len(proof.siblings) != (proof.leaf_count - 1).bit_length()
    ):
        return False
    node, index, width = txid, proof.index, proof.leaf_count
    for sibling in proof.siblings:
        if not _hash_id(sibling):
            return False
        if (index ^ 1) >= width:
            if node != sibling:  # Bitcoin duplicates an unpaired final node.
                return False
        elif node == sibling:
            return False  # Reject an ambiguous duplicate rather than a padded node.
        node = hash256(sibling + node if index & 1 else node + sibling)
        index //= 2
        width = (width + 1) // 2
    return node == root


def _observation_scope(policy, tip, outpoint, observation):
    if observation is None:
        return "missing"
    if tip is None:
        return "tip_unavailable"
    if policy.observation_source is None or observation.source != policy.observation_source:
        return "source_not_accepted"
    if observation.network != policy.network:
        return "wrong_network"
    if observation.outpoint != outpoint:
        return "wrong_outpoint"
    if observation.tip_hash != tip:
        return "different_tip"
    if not observation.evidence_id or observation.status not in ("spent", "unspent"):
        return "invalid_observation"
    return "at_adopted_tip"


def replay_chain_evidence(
    policy: ChainPolicy,
    snapshot: HeaderSnapshot,
    outpoint: Outpoint,
    proof: MerkleProof | None = None,
    *,
    observation: OutpointObservation | None = None,
) -> ChainEvidence:
    """Check inclusion at an adopted view; report status only from an observation."""
    if (
        not policy.network or not _hash_id(policy.checkpoint_hash) or not _hash_id(policy.tip_hash)
        or type(policy.checkpoint_height) is not int or policy.checkpoint_height < 0
        or type(policy.min_confirmations) is not int or policy.min_confirmations < 1
    ):
        raise ValueError("invalid reviewer chain policy")
    if not _hash_id(outpoint.txid) or type(outpoint.vout) is not int or not 0 <= outpoint.vout <= 0xFFFFFFFF:
        raise ValueError("invalid outpoint")

    hashes = _matched_snapshot(policy, snapshot)
    tip = hashes[-1] if hashes else None
    inclusion, confirmation, confirmations, included_height = "unknown", "unknown", None, None
    if hashes and proof is not None:
        if not _hash_id(proof.block_hash):
            inclusion = "invalid_merkle_proof"
        elif proof.block_hash not in hashes:
            inclusion = "block_not_on_view"
        else:
            offset = hashes.index(proof.block_hash)
            if _merkle_matches(outpoint.txid, proof, snapshot.headers[offset][36:68]):
                inclusion = "included"
                included_height = policy.checkpoint_height + offset
                confirmations = len(hashes) - offset
                confirmation = "threshold_met" if confirmations >= policy.min_confirmations else "insufficient"
            else:
                inclusion = "invalid_merkle_proof"

    scope = _observation_scope(policy, tip, outpoint, observation)
    return ChainEvidence(
        outpoint, policy.network, "matched_reviewer_tip" if hashes else "snapshot_mismatch",
        tip, policy.checkpoint_height + len(hashes) - 1 if hashes else None,
        inclusion, proof.block_hash if proof is not None else None, included_height,
        confirmation, confirmations,
        observation.status if scope == "at_adopted_tip" else "unknown", scope,
        observation.source if observation is not None else None,
        observation.evidence_id if observation is not None else None,
    )
