"""Compare both actual 14-row histories. No verifier, prover or network calls."""
from dataclasses import replace
from pathlib import Path
import json

from check_batch_claim import check
from check_claim_statement import load
from claim_abi import measure, require_native
from claim_lineage import rules, verify_lineage

FIXTURE = Path(__file__).parent / "fixtures/claim-abi.json"


def vectors():
    rows = load("history")
    claim, = load("claim")
    policies, path = rules()
    yield "v10", rows, claim, policies["money"], verify_lineage(claim, rows, policies, path)
    yield "v11", *check(abi_only=True)


def main():
    pinned = json.loads(FIXTURE.read_text())
    for name, rows, claim, policy, result in vectors():
        actual = measure(rows, claim, policy, result)
        assert len(rows) == 14 and actual == pinned[name]
        limbs = actual["public_limbs_le"]
        assert len(limbs) == 7
        decoded = b"".join(int(x).to_bytes(31 if i < 6 else 5, "little") for i,x in enumerate(limbs))
        assert decoded.hex() == actual["public_hex"]
        for code in (policy.lease_code, policy.lease_code + b"\x00"):
            try:
                require_native(code, rows[11].outputs[7].script)
            except NotImplementedError:
                continue
            raise AssertionError("unexpected approved verifier")
        print(name, actual["public_sha256"], actual["history_bytes"], actual["claim_bytes"])
        for key, value in dict(root=["00"*32, 0], domain="00"*32, round="00"*32,
                               terminal="moneygod.", lease=[rows[7].txid(), 0],
                               lease_output_sha256="00"*32, initial_credits=20,
                               endpoint_credits=52500).items():
            try:
                measure(rows, claim, policy, {**result, key:value})
            except ValueError:
                continue
            raise AssertionError(key)
        changed = replace(claim, inputs=(replace(claim.inputs[0], vout=1), *claim.inputs[1:]))
        try:
            measure(rows, changed, policy, result)
        except ValueError as exc:
            assert "different CLAIM input" in str(exc)
        else:
            raise AssertionError("wrong slot")
        if name == "v11":
            swapped = replace(claim, inputs=(claim.inputs[0], claim.inputs[2], claim.inputs[1], claim.inputs[3]))
            other = measure(rows, swapped, policy, result)
            assert other["public_hex"] == actual["public_hex"]
            assert other["prevouts_hash256"] != actual["prevouts_hash256"]
            short = replace(claim, outputs=(claim.outputs[0], replace(claim.outputs[1], value=199)))
            assert measure(rows, short, policy, result)["outputs_hash256"] != actual["outputs_hash256"]
    assert pinned["v10"]["lease_code_sha256"] != pinned["v11"]["lease_code_sha256"]
    print("Both locks unapproved for native lineage verification")


if __name__ == "__main__":
    main()
