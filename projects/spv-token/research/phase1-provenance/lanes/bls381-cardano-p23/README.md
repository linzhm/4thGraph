# Native BLS12-381 Cardano P23

This lane starts at the shared research snapshot `73ba2848f97034888934871fa3597b23e5a81f45`. It owns the native BLS12-381 two-parent comparison, the Cardano phase-one importer and the experimental circuit-specific phase-two path. It uses the [pinned research snapshot](https://github.com/linzhm/4thGraph/tree/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance) and the [merged Stage 1 index](https://github.com/linzhm/4thGraph/blob/4e91b1e185d71ac4693af82de33327ca4de08c08/projects/spv-token/docs/stage-1-research.md). It consumes no BN254 lane builds, keys or receipts.

Both lanes use the shared snapshot’s pinned Go sources and dependencies. The verifier compiler may compile common support code from that snapshot.

## Fixed fixture and measurements

The signed offline merge spends two distinct approved mints of 30 and 40 units and outputs 25 and 45. The native gnark Groth16 relation preserves the commitment check, validates both mint receipts and checks the actual signed transfer in 6,219,600 rows at 2²³. The archived merge proof used public Cardano BLS12-381 phase-one points and one local experimental phase two. It took 68.642 s to prove once set up. The actual successor spent the selected 45 and paid 44 plus 1. It verified the merge proof under the fixed merge VK, used a separate local experimental key, and took 42.573 s to prove in 3,144,294 rows at 2²². [Merge result](../../versions/lab-v1/p23/phase1bridge/join-resources/results.json) · [Resource capture](../../versions/lab-v1/p23/phase1bridge/join-resources/resources.json) · [Successor result](../../versions/lab-v1/p23/native381/local-next/next.json)

Each detached proof is 292 B. The merge and successor cold receipts are 662 and 660 B including the opening, each with one verification and no ancestor data. Chain inclusion and current unspentness remain unknown for these two offline payments. The separate full-ancestry Circom comparison compiled to 10,672,893 rows at P24 and only its witness was checked. [Merge receipt](../../versions/lab-v1/p23/native381/cardano-merge/) · [Successor receipt](../../versions/lab-v1/p23/native381/local-next/) · [Approved fixture and VK pins](../../versions/lab-v1/p23/native381/approved-receivers.json) · [Circom counts](../../versions/lab-v1/p23/native/full-compile.json)

## Build and replay

Run from `projects/spv-token/research/phase1-provenance` with Go 1.26.8 and Python 3. The public checkout supports the verifier build and replay of the published log pins. Every run has its own scratch root.

```sh
set -eu
lane_dir=$(mktemp -d "${TMPDIR:-/tmp}/spv-bls381-cardano-p23.XXXXXX")
mkdir "$lane_dir/tmp" "$lane_dir/bin" "$lane_dir/setup" "$lane_dir/artifacts"
export TMPDIR="$lane_dir/tmp" GOCACHE="$lane_dir/go-cache"
(cd p23/phase1bridge && go test -mod=readonly -run '^TestOfficialLogPins$' ./...)
python3 p23/native381/run.py build-verifier --out "$lane_dir/bin"
```

For exact cold replay, set `SPV_PROVENANCE_BUNDLE` to the absolute path of the authorized local `spv-token-provenance.bundle` and continue in the same shell. The bundle contains the matching test VKs omitted from the public checkout. Both commands above and the cold replay below run without a Cardano transcript or new proofs.

```sh
git clone -q -b research/spv-provenance "${SPV_PROVENANCE_BUNDLE:?set the absolute bundle path}" "$lane_dir/archive"
test "$(git -C "$lane_dir/archive" rev-parse HEAD)" = 7535ed60209091fb0a4c0dcbb0a471590af5492d
(
  cd "$lane_dir/archive/projects/spv-token-provenance-lab"
  python3 p23/native381/replay_archived.py merge next --verifier "$lane_dir/bin/p23-verifier"
) > "$lane_dir/artifacts/cold.jsonl"
```

For future proving, the original bundle records the signed inputs in `versions/lab-v1/reference.json` and the phase-two entry and verified transcript fingerprint in `p23/phase1bridge/README.md` and `p23/cardano-source.md`. Use a separately obtained and verified read-only phase-one file. Keep the phase-two keys and scratch under this lane's `setup/`, and native circuit exports, witnesses, logs and receipts under its `artifacts/`. Use fresh subdirectories for each setup and issuance. The public checkout does not include the phase-one file, historical test VKs or original signing fixture inputs. [Phase-one transfer record](../../versions/lab-v1/p23/cardano/download.json) · [Cardano publisher](https://github.com/p0tion-tools/cardano-ppot#prepared-and-truncated-files)

## Stage 2 acceptance boundary

After merging previously transferred inputs in a new approved profile, prove two consecutive spends under that profile's same fixed repeat VK. The current BLS successor has a stage-specific key and pins the merge VK. The current merge takes two distinct mint producers, so same-transaction sibling inputs are outside its accepted shape. Compatibility with the historical bootstrap VK requires a separate transition fixture and result.

Test two independent transfer histories and a merge with a shared nonconflicting ancestor. In the second case count identical history once and reject conflicting use of any spent outpoint under the chosen authenticated chain or history rule. Test two distinct vouts of one producer transaction if supported, checking each actual outpoint and amount. Otherwise mark the shape unsupported. Reject exact duplicate outpoints. Keep historical authorization, inclusion and current spend status separate. These Stage 2 cases have no results in this lane yet.
