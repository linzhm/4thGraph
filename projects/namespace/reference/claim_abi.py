"""Fixture ABI for a future single verifier. No proof construction or acceptance."""
from hashlib import sha256
from struct import pack

from claim_lineage import statement
from namespace_project.path import tx
from namespace_project.single_claim import identity
from namespace_project.direct_fixed_lease import lease_state


def digest(data):
    return sha256(data).digest()


def lineage_bytes(result):
    """Fixed 191 bytes for the money. vectors only. Outpoints are wire order."""
    def point(pair):
        return bytes.fromhex(pair[0])[::-1] + pack("<I", pair[1])

    if result["terminal"] != "money.":
        raise ValueError("unsupported terminal")
    raw = (b"YNSLIN01" + point(result["root"]) + bytes.fromhex(result["domain"])
           + b"\x06money." + bytes.fromhex(result["round"]) + point(result["lease"])
           + bytes.fromhex(result["lease_output_sha256"])
           + pack("<II", result["initial_credits"], result["endpoint_credits"]))
    if len(raw) != 191:
        raise ValueError("unexpected statement length")
    return raw


def measure(rows, claim, policy, result):
    """Compare a replay projection to actual bytes. Caller supplies already replayed rows."""
    endpoint = rows[-1].outputs[0]
    domain, terminal, origin = identity(endpoint)
    code = endpoint.script[132:]
    if code != policy.lease_code or domain != policy.domain:
        raise ValueError("different compiled Lease")
    expected = dict(root=[rows[0].txid(), 0], domain=domain.hex(), terminal=terminal.decode(),
                    round=origin.hex(), lease=[rows[-1].txid(), 0],
                    lease_output_sha256=digest(endpoint.serialize()).hex(),
                    initial_credits=lease_state(policy, rows[7].outputs[0]).credits,
                    endpoint_credits=lease_state(policy, endpoint).credits)
    if statement(result) != statement(expected):
        raise ValueError("replay projection differs from transaction bytes")
    public = lineage_bytes(result)
    if claim.inputs[0].outpoint() != public[115:151] or claim.outputs[0] != endpoint:
        raise ValueError("different CLAIM input or successor")
    image = tx.preimage_forkid(claim, 0, endpoint.value, code, 65)
    prevouts = tx.hash256(b"".join(i.outpoint() for i in claim.inputs))
    outputs = tx.hash256(b"".join(o.serialize() for o in claim.outputs))
    if (image[4:36], image[68:104], image[-40:-8]) != (prevouts, public[115:151], outputs):
        raise ValueError("ForkID binding mismatch")
    # Six 31-byte limbs plus a final five bytes. No reduction modulo the field.
    limbs = [str(int.from_bytes(public[i:i+31], "little")) for i in range(0, len(public), 31)]
    return dict(public_limbs_le=limbs, share_code_sha256=digest(rows[11].outputs[7].script).hex(),
                public_hex=public.hex(), public_sha256=digest(public).hex(),
                statement_sha256=digest(statement(result)).hex(), lease_code_sha256=digest(code).hex(),
                verifier_code_sha256=None, verifier_key_sha256=None, native_ready=False,
                claim_txid=claim.txid(), prevouts_hash256=prevouts.hex(), outputs_hash256=outputs.hex(),
                history_bytes=sum(len(t.serialize()) for t in rows), claim_bytes=len(claim.serialize()),
                script_sig_bytes=[len(i.script) for i in claim.inputs], lease_code_bytes=len(code))


# Deployment-owned map (relation tag, Lease code hash, share code hash) ->
# (SHA256 of emitted verifier instructions, SHA256 of pinned verification key bytes).
# No mapping exists for the two measured locks. A new lock requires a new review.
_APPROVED = {}


def require_native(lease_code, share_code):
    key = (b"YNSLIN01", digest(lease_code), digest(share_code))
    if key not in _APPROVED:
        raise NotImplementedError("YNSLIN01 has no approved native verifier for these locks")
    return _APPROVED[key]
