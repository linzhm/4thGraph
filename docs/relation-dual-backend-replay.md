# Replaying one Forth relation with Script and Groth16

[简体中文](relation-dual-backend-replay.zh-CN.md) · [Delivery interface design](project-verification-abi.md)

This experiment builds a direct Script lock and a BLS12-381 Groth16 verifier lock from the same [`verify-state.fth`](../projects/proof-counter/verify-state.fth). Each replay has its own deployment and outpoint. They check the same public `current → next → route` relation and the same kinds of transaction constraints; they do not produce the same transaction. At input 19, both expect next state 20 and route 1.

## Generate a test setup and replay

You need Python 3.11, the project's Python dependencies, pinned chain-gang, Node.js/npm and `npx`. `tools/verify_node.sh` downloads and checks BSV Node 1.2.3 and runs an isolated regtest. Run from the repository root; choose a free port if 18448 is in use. `test_dir` contains this run and is printed at the end.

**This setup is for local testing only and must not be used in production.** The published test entropy and local test ceremony do not provide a trusted production setup. A Groth16 deployment needs a setup established and validated under its own trust requirements, with a verified match to its circuit.

```sh
export PYTHONPATH="$PWD/src:$PWD${PYTHONPATH:+:$PYTHONPATH}"
test_dir="$(mktemp -d "${TMPDIR:-/tmp}/4thgraph-relation-XXXXXX")"
cat > "$test_dir/keys.json" <<'JSON'
{"review":"029161e487c96291e13bb1617803ca688e0cd30f89d92071bc55e55faac43287c2","settle":"036b0d5531304e6c0ee6f5757120c7f3ef6cc877528c1383e7950e79667b0aabf3"}
JSON

python3 -m fourthgraph.verification.circuit_backend \
  projects/proof-counter/verify-state.fth --output "$test_dir/counter.circom"
(
  cd "$test_dir"
  npx --yes --package=circom2@0.2.22 circom2 counter.circom \
    --r1cs --sym --wasm --O1 --prime bls12381
  npx --yes --package=snarkjs@0.7.5 snarkjs powersoftau new bls12381 8 base.ptau
  npx --yes --package=snarkjs@0.7.5 snarkjs powersoftau contribute \
    base.ptau contributed.ptau --name=regtest -e=known-regtest-only-entropy
  npx --yes --package=snarkjs@0.7.5 snarkjs powersoftau prepare phase2 \
    contributed.ptau phase2.ptau
  npx --yes --package=snarkjs@0.7.5 snarkjs groth16 setup \
    counter.r1cs phase2.ptau test.zkey
)

REGTEST_RPC_PORT=18448 bash tools/verify_node.sh --profile raised -- \
  python3 -m fourthgraph.verification.plan projects/proof-counter/verify-state.fth \
  --keys "$test_dir/keys.json" --current 19 --target both --policy allow-direct \
  --replay --output "$test_dir/script-replay.json"

REGTEST_RPC_PORT=18448 bash tools/verify_node.sh --profile raised -- \
  python3 -m fourthgraph.verification.plan projects/proof-counter/verify-state.fth \
  --keys "$test_dir/keys.json" --current 19 --target both --policy require-groth16 \
  --groth16 "$test_dir/test.zkey" "$test_dir/phase2.ptau" \
  --replay --output "$test_dir/groth16-replay.json"

printf 'Reports and test-only setup: %s\n' "$test_dir"
```

Direct Script is the only eligible candidate in the first command; the second requires Groth16. The planner checks the setup against the generated R1CS, creates and verifies a proof, then checks the spend with both chain-gang and Node. Reports record the selected layout, actual deployment and spend, state and route, and rejection of an incorrect terminal and a witness from another outpoint. Groth16 also checks an old proof from another outpoint paired with the correct new preimage. The two reports separately record Node mempool admission, mining and engine verdicts.

These are experimental artifacts, including a generated proving key, exact Script and large reports; they need not be committed. A release must separately decide which manifest, build inputs, acceptance results and parameters it ships, and identify any test setup as such.

Optionally run the automated differential test with the same test setup. It tests `19 → 20` and the wrapping boundary `4294967295 → 0` on both backends. Each case starts an independent `raised` regtest, targets `chronicle-v2`, and checks actual transactions and rejection cases:

```sh
FOURTHGRAPH_RELATION_REPLAY=1 \
FOURTHGRAPH_RELATION_ZKEY="$test_dir/test.zkey" \
FOURTHGRAPH_RELATION_PTAU="$test_dir/phase2.ptau" \
REGTEST_RPC_PORT=18448 \
  python3 -m unittest tests.test_relation_backends_node -v
```

## Scope

The circuit's `current`, `next`, `route` and transaction-binding digest are public; it has no private business input. This runs real Groth16 proving, but **does not demonstrate private business-data protection**. A transparent R1CS assignment provides no zero knowledge. This example implements neither recursive proofs, issuance provenance, a general CPN circuit nor holder authorization for the newer contract; it also does not prove that a UTXO remains unspent. Deployment and confirmation depend on the target node, fees and chain state.

The transaction creates a P2PK terminal output and a zero-value `OP_RETURN` receipt for the next state; the receipt is not a spendable successor state UTXO. The lock does not check a business `holder` signature. Both proof and direct paths above use the existing Python planner and replay harness; they are not yet integrated into the new delivery WASM interface.
