"""Replay public fixture bytes without a signer, wallet, chain or proof backend."""
import gzip
import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from ecdsa import BadSignatureError

from claim_lineage import parse_history, rules, statement, verify_lineage
from namespace_project.direct_fixed_lease import lease_state
from namespace_project.single_claim import candidate
from offline_path_terminal import sponsor

HERE = Path(__file__).parent / "fixtures/claim-v10"


def load(name):
    with gzip.open(HERE / (name + ".hex.gz")) as stream:
        return parse_history(stream.read(8388609))


def vectors():
    rows = load("history")
    claim, = load("claim")
    policies, path = rules()
    issued, sale, moved = rows[7], rows[11], rows[-1]
    early = candidate(issued, sale, sponsor(issued, 0), lease_state(policies["money"], issued.outputs[0]).owner)

    def replay(transaction, history):
        return statement(verify_lineage(transaction, history, policies, path))

    return rows, claim, replay, replay(early, rows[:-1]), replay(claim, rows)


def main():
    rows, claim, replay, initial, final = vectors()
    assert len(rows) == 14
    assert initial == (HERE / "issued.json").read_bytes().removesuffix(b"\n")
    assert final == (HERE / "transferred.json").read_bytes().removesuffix(b"\n")
    assert claim.txid() == json.loads((HERE.parents[2] / "docs/offline-claim-v10.json").read_text())["claim"]
    public = json.loads(final)
    assert public["initial_credits"] == json.loads(initial)["endpoint_credits"] == 52500
    assert public["endpoint_credits"] == 105000
    assert initial != final
    assert final == replay(claim, rows)
    assert json.loads(initial)["lease"] == [rows[7].txid(), 0]
    assert public["lease"] == [rows[-1].txid(), 0]
    for field, changed in dict(root=["00"*32, 0], domain="00"*32, terminal="moneygod.",
                               round="00"*32, lease=json.loads(initial)["lease"],
                               lease_output_sha256="00"*32, initial_credits=20,
                               endpoint_credits=52500).items():
        if statement({**public, field: changed}) == final:
            raise AssertionError(field)
        print("statement mismatch", field)

    def reject(transaction, history, error, reason):
        try:
            replay(transaction, history)
        except error as exc:
            assert reason in str(exc), str(exc)
            print("replay rejected", reason or type(exc).__name__)
            return
        raise AssertionError("accepted changed witness")

    reject(claim, [replace(rows[0], locktime=1), *rows[1:]], ValueError, "wrong compiled v10 root")
    wrong_slot = replace(claim, inputs=(replace(claim.inputs[0], vout=1), *claim.inputs[1:]))
    reject(wrong_slot, rows, ValueError, "Lease input differs")
    moved = rows[-1]

    def rebound(parent):
        return replace(claim, inputs=(replace(claim.inputs[0], txid=parent.txid_wire()), *claim.inputs[1:]),
                       outputs=(parent.outputs[0], *claim.outputs[1:]))

    copy = replace(moved, inputs=(replace(moved.inputs[0], txid=b"X"*32), moved.inputs[1]))
    reject(rebound(copy), rows, ValueError, "Lease input differs")
    reject(rebound(copy), [*rows[:-1], copy], ValueError, "disconnected source outpoint")
    # Rebind the consumer too. A different valid-sized owner must still have
    # the previous holder's authorization for that exact successor.
    lock = moved.outputs[0].script
    other = replace(moved.outputs[0], script=lock[:35] + b"W"*20 + lock[55:])
    altered = replace(moved, outputs=(other, *moved.outputs[1:]))
    reject(rebound(altered), [*rows[:-1], altered], BadSignatureError, "Signature verification failed")
    print("14 predecessors, canonical statement SHA256", sha256(final).hexdigest())


if __name__ == "__main__":
    main()
