"""Uncompressed, fixture-only v10 relation. No chain, heights, or pinned Lease IDs."""
import json
from hashlib import sha256
from pathlib import Path

from namespace_project.direct_fixed_lease import lease_state
from namespace_project.direct_fixed_source import load_deploy, compile_profile
from namespace_project.path import PathState, tx
from namespace_project.single_claim import deployment, edge, identity
from offline_path_cli import checked_edge
from offline_path_terminal import replay

BASE = Path(__file__).resolve().parents[1] / "contract/direct-fixed"
TARGET = "money"
CHILD = "moneygod"


def rules(*, batch=False):
    return deployment(load_deploy(BASE/"cases.named-five-v10.json"),
                      compile_profile(load_deploy(BASE/"cases.raises-five-v9.json")), batch=batch)


def read_history(file):
    # Same raw hex lines as path-open, with no new witness or attestation format.
    with file.open("rb") as stream:
        data = stream.read(8388609)
    return parse_history(data)


def parse_history(data):
    if len(data) > 8388608 or data.count(b"\n") > 64:
        raise ValueError("oversized fixture history")
    rows = []
    for encoded in data.split(b"\n"):
        if not encoded:
            continue
        raw = tx.Transaction.parse(bytes.fromhex(encoded.decode("ascii")))
        if not raw.inputs or not raw.outputs or raw.serialize().hex().encode() != encoded:
            raise ValueError("invalid fixture transaction")
        rows.append(raw)
    return rows


def _heads(rows, policies, path):
    """Independently derive the actual inputs from host-selected compiled fixture rules.

    One straight Path and no intervening auction BID. Only OPEN, SETTLE and
    holder TRANSFER are accepted as terminal edges in this fixture.
    """
    root = tx.Transaction((tx.Input(b"R"*32, 0),), (path.path(PathState()),))
    if not rows or rows[0] != root:
        raise ValueError("wrong compiled v10 root")
    parent, vout, prefix = root, 0, ""
    heads = {}
    sale = None
    initial = None
    for raw in rows[1:]:
        point = raw.inputs[0].outpoint()
        if point == tx.Input(parent.txid_wire(), vout).outpoint() and len(prefix) < len(CHILD):
            char = CHILD[len(prefix)]
            prefix += char
            policy = edge(path, policies, prefix)
            parent = checked_edge(policy, parent, vout, char, raw=raw)
            vout = len(parent.outputs)-1
            if prefix in policies:
                heads[prefix] = ("free", parent)
            continue

        for name, (role, previous) in heads.items():
            if point == tx.Input(previous.txid_wire(), 0).outpoint():
                next_role = replay(policies[name], role, previous, raw)
                if name == TARGET and role == "opened":
                    initial = lease_state(policies[name], raw.outputs[0]).credits
                if name == CHILD and next_role == "opened":
                    sale = raw
                heads[name] = (next_role, raw)
                break
        else:
            raise ValueError("disconnected source outpoint")

    return root, heads, initial, sale


def _projection(root, lease, policies, initial):
    output = lease.outputs[0]
    domain, terminal, origin = identity(output)
    state = lease_state(policies[TARGET], output)
    if (domain, terminal, origin) != (policies[TARGET].domain, b"money.", state.round_id):
        raise ValueError("unexpected rooted identity")
    return dict(root=[root.txid(), 0], domain=domain.hex(), terminal=terminal.decode(), round=origin.hex(),
                lease=[lease.txid(), 0], lease_output_sha256=sha256(output.serialize()).hexdigest(),
                initial_credits=initial, endpoint_credits=state.credits)


def issuance(rows, policies, path):
    """Derive the money. checkpoint from just the eight issuance rows."""
    root, heads, initial, sale = _heads(rows, policies, path)
    if len(rows) != 8 or initial is None or sale is not None or heads[TARGET] != ("lease", rows[-1]):
        raise ValueError("expected root, five expansions, OPEN and SETTLE")
    return _projection(root, rows[-1], policies, initial)


def verify_lineage(claim, rows, policies, path, *, batch=False):
    root, heads, initial, sale = _heads(rows, policies, path)
    if initial is None or sale is None or any(heads.get(k, (None,))[0] != "lease" for k in (TARGET, CHILD)):
        raise ValueError("incomplete terminal histories")
    lease = heads[TARGET][1]
    if len(claim.inputs) != (4 if batch else 3) or claim.inputs[0].outpoint() != tx.Input(lease.txid_wire(), 0).outpoint():
        raise ValueError("CLAIM Lease input differs from derived head")
    if claim.inputs[1].outpoint() != tx.Input(sale.txid_wire(), 7).outpoint():
        raise ValueError("CLAIM share input differs from derived OPEN")
    if not claim.outputs or claim.outputs[0] != lease.outputs[0]:
        raise ValueError("CLAIM changed rooted state")
    return dict(_projection(root, lease, policies, initial), share=[sale.txid(), 7], transactions=len(rows))


def statement(replay_result):
    """Canonical fixture bytes derived after replay. No attestation or proof."""
    fields = ("root", "domain", "terminal", "round", "lease", "lease_output_sha256",
              "initial_credits", "endpoint_credits")
    return json.dumps({key: replay_result[key] for key in fields}, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=True).encode("ascii")
