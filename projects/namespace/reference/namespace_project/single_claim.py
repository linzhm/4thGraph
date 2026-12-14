"""One locked OPEN share. Script binds the parent, a selected view must prove currency."""
from dataclasses import replace
from .direct_fixed_bid import script, tx, payments
from .direct_fixed_lease import lease_state
from .direct_fixed_delivery import free_output
from .direct_fixed_source import compile_profile
from .path import compile_path


def identity(output):
    """Read immutable root and terminal in the first scriptCode push, without tracing Path."""
    raw = output.script
    if raw[:3] != b"\x4c\x81\x03" or len(raw) < 173 or raw[131] != 171:
        raise ValueError("expected named Lease")
    end = 133+raw[132]
    if raw[end:end+1] != b"\x75" or raw[165:end] not in (b"money.", b"moneygod."):
        raise ValueError("invalid named Lease identity")
    return raw[133:165], raw[165:end], raw[3:35]


def deployment(profile, legacy, *, batch=False):
    policies = {n: compile_profile(profile, terminal=n.encode()+b".", batch=batch) for n in ("money", "moneygod")}
    path = compile_path(free_output(legacy), five=True,
                        named={n: free_output(p) for n, p in policies.items()})
    return policies, path


def edge(path, policies, label):
    return replace(path, free_output=free_output(policies[label])) if label in policies else path


def candidate(lease, sale, funds, recipient):
    inputs = (tx.Input(lease.txid_wire(), 0), tx.Input(sale.txid_wire(), 7), tx.Input(funds.txid_wire(), 0))
    return tx.Transaction(inputs, (lease.outputs[0], tx.Output(100, payments.p2pkh_lock(recipient))))


def material(policy, lease, sale, claim):
    def image(i, output, code):
        return tx.preimage_forkid(claim, i, output.value, code, 65)
    share = sale.outputs[7]
    preimage = image(0, lease.outputs[0], policy.lease_code)
    other = claim.inputs[1].outpoint()+claim.inputs[2].outpoint()
    witness = (script.push(claim.inputs[2].outpoint()) + script.push(lease.serialize())
               + script.push(image(1, share, share.script)))
    return other, preimage, witness


def prepare(policies, lease, sale, funds):
    policy = policies["money"]
    old = lease_state(policy, lease.outputs[0])
    if identity(lease.outputs[0]) != (policy.domain, b"money.", old.round_id):
        raise ValueError("wrong root, terminal or round")
    if len(sale.outputs) <= 7 or sale.outputs[7] != tx.Output(100, policies["moneygod"].locked_share):
        raise ValueError("missing locked share")
    if funds.outputs != (tx.Output(5000, b"\x51"),):
        raise ValueError("wrong fixture sponsor")
    result = candidate(lease, sale, funds, old.owner)
    if len({i.outpoint() for i in result.inputs}) != 3 or any(
            i.outpoint() == result.inputs[2].outpoint() for parent in (lease, sale) for i in parent.inputs):
        raise ValueError("repeated or spent sponsor")
    return result
