"""Check a confirmed character-Path allocation from a locally pinned root.

This is a source-verification primitive, not an online resolver.  The caller
must independently approve the root, Path code, Free output and native-valid
chain view.  Inclusion does not establish currentness.  In particular, this
module does not make the fixed-slot fixture into a name-bound namespace or
authenticate a parent domain's authority to create the pinned Path root.
"""

from dataclasses import dataclass

from yns_beef import _feed_operation
from yns_lease_lineage import _confirmed_transactions, _display, _outpoint

ALPHABET = b"abcdefghijklmnopqrstuvwxyz0123456789-"
MASK_SIZE = len(ALPHABET)
MAX_LABEL = 63
MAX_STEPS = MASK_SIZE * MAX_LABEL


def _label(value):
    if not isinstance(value, str):
        raise ValueError("expected a canonical ASCII label")
    try:
        raw = value.encode("ascii")
    except UnicodeEncodeError as error:
        raise ValueError("expected a canonical ASCII label") from error
    if (not raw or len(raw) > MAX_LABEL or raw[:1] == b"-" or raw[-1:] == b"-"
            or any(char not in ALPHABET for char in raw)):
        raise ValueError("expected a canonical ASCII label")
    return raw


def _push(data):
    # Path state is 37..100 bytes: only these two encodings are canonical.
    return (bytes([len(data)]) if len(data) < 76 else b"\x4c" + bytes([len(data)])) + data


@dataclass(frozen=True)
class PathPolicy:
    """Locally approved Path code and its exact Free output, not wire data."""

    code: bytes
    amount: int
    free_output: object

    def __post_init__(self):
        if not isinstance(self.code, bytes) or not self.code:
            raise ValueError("Path code must be locally approved, nonempty bytes")
        if type(self.amount) is not int or not 0 < self.amount <= 2_100_000_000_000_000:
            raise ValueError("invalid Path reserve")

    def output(self, tx, mask, prefix):
        return tx.Output(self.amount, _push(mask + prefix) + b"\xab" + self.code)


@_feed_operation
def verify_path_allocation(payload, feed, *, target, root_outpoint, label, steps, policy):
    """Verify a Path route and return its actual Free outpoint.

    ``steps`` is the ordered sequence of displayed transaction IDs. BEEF
    authenticates inclusion on ``target``; the locally selected node-valid
    chain view is responsible for Script execution and double-spend exclusion.
    This API checks exact outputs and actual input edges, not input witnesses.
    No claim is made that the resulting Free is unspent or was opened.

    BEEF parsing also enforces its 32 MiB limit and the host-configured feed
    event limit (256 by default). The latter counts the root and any unrelated
    included transactions as well as route steps. Hosts allowing longer routes
    must explicitly configure a suitable limit and resource budget.
    """
    path = _path_request(root_outpoint, label, steps, policy)
    free = _verified_free(path, policy, _confirmed_transactions(payload, feed, target), feed.tx)
    return {"root_outpoint": root_outpoint.copy(), "label": label,
            "free_outpoint": _display(*free), "target": target, "currentness": "not_checked"}


def _path_request(root_outpoint, label, steps, policy):
    if not isinstance(policy, PathPolicy):
        raise ValueError("expected a locally approved Path policy")
    name = _label(label)
    root = _outpoint("approved Path root", root_outpoint)
    if not isinstance(steps, (tuple, list)) or not 0 < len(steps) <= MAX_STEPS:
        raise ValueError("expected an ordered Path route within the step limit")
    step_ids = tuple(_outpoint("Path step", {"txid": txid, "vout": 0})[0] for txid in steps)
    return root, name, step_ids


def _verified_free(path, policy, indexed, tx):
    """Follow a checked path request through authenticated transactions."""
    (root_id, vout), name, steps = path
    root = indexed.get(root_id)
    mask, prefix = bytes(MASK_SIZE), b""
    if (root is None or vout >= len(root.tx.outputs)
            or root.tx.outputs[vout] != policy.output(tx, mask, prefix)):
        raise ValueError("BEEF does not prove the approved empty Path root")

    point = tx.Input(root_id, vout).outpoint()
    previous_position = root.position
    used = {root_id}
    for index, step_id in enumerate(steps):
        current = indexed.get(step_id)
        if current is None or step_id in used or current.position <= previous_position:
            raise ValueError("Path step missing, repeated, or out of chain order")
        used.add(step_id)
        previous_position = current.position
        actual = current.tx
        if (len(actual.inputs) != 2 or actual.inputs[0].outpoint() != point
                or actual.inputs[1].outpoint() == point):
            raise ValueError("Path step does not consume the actual Path and distinct sponsor")
        if len(actual.outputs) not in (2, 3):
            raise ValueError("Path step has unexpected outputs")
        # Read the child's state only to choose an ordinal; the complete output
        # vector is reconstructed below, including exact code and reserve.
        child_script = actual.outputs[-1].script
        suffix = b"\xab" + policy.code
        if not child_script.endswith(suffix):
            raise ValueError("child Path does not use the approved code")
        encoded = child_script[:-len(suffix)]
        state = encoded[2:] if encoded[:1] == b"\x4c" else encoded[1:]
        child = state[MASK_SIZE:]
        if (len(child) != len(prefix) + 1 or not child.startswith(prefix)
                or child[-1] not in ALPHABET or len(child) > MAX_LABEL):
            raise ValueError("child Path is not a canonical single-character extension")
        char = child[-1]
        if char == ord("-") and len(prefix) in (0, MAX_LABEL - 1):
            raise ValueError("invalid hyphen position")
        ordinal = ALPHABET.index(char)
        if mask[ordinal]:
            raise ValueError("Path branch has already been allocated")
        next_mask = mask[:ordinal] + b"\x01" + mask[ordinal + 1:]
        parent_output = policy.output(tx, next_mask, prefix)
        child_output = policy.output(tx, bytes(MASK_SIZE), child)
        expected = ((parent_output, child_output) if char == ord("-")
                    else (policy.free_output, parent_output, child_output))
        if actual.outputs != expected:
            raise ValueError("Path outputs do not match the approved transition")
        if child == name:
            if index != len(steps) - 1:
                raise ValueError("allocation must be the final Path step")
            return step_id, 0
        if name.startswith(child):
            point = tx.Input(step_id, len(expected) - 1).outpoint()
            mask, prefix = bytes(MASK_SIZE), child
        elif name.startswith(prefix) and len(prefix) < len(name):
            point = tx.Input(step_id, len(expected) - 2).outpoint()
            mask = next_mask
        else:
            raise ValueError("Path route does not lead to the requested label")
    raise ValueError("Path route does not allocate the requested label")
