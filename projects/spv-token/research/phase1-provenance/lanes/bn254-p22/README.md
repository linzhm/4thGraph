# BN254 split recursion at P22

This lane starts at the shared research snapshot `73ba2848f97034888934871fa3597b23e5a81f45`. It owns the BN254 split baseline for a maximum per-stage domain of 2²². Source, approved payment requests and small historical receipts come from the [pinned research snapshot](https://github.com/linzhm/4thGraph/tree/73ba2848f97034888934871fa3597b23e5a81f45/projects/spv-token/research/phase1-provenance). The [merged Stage 1 index](https://github.com/linzhm/4thGraph/blob/4e91b1e185d71ac4693af82de33327ca4de08c08/projects/spv-token/docs/stage-1-research.md) records the comparison. This lane consumes no builds, keys or receipts produced by the Cardano lane.

Both lanes use the shared snapshot’s pinned Go sources and dependencies. The verifier compiler may compile common support code from that snapshot.

## Fixed fixture and measurements

Two distinct approved mints issue 30 and 40 units. A signed `2→2` merge creates 25 and 45 units. Two further spends produce 44 and then 43 units in the selected outputs. Pair, merge and repeat use 3,290,435, 3,111,446 and 3,493,978 rows, all at P22. The two repeat proofs use the same experimental VK. The monolithic comparator reached 4,715,901 rows and stopped at witness solving. Cold merge or repeat verifies one proof, reads 566 or 564 B including the opening, and reads no ancestor transactions or proofs. [Sizing and component counts](../../versions/lab-v1/bn-recursive-sizes.json) · [Proofs and measurements](../../versions/lab-v1/bn-proofs/) · [Approved case and key fingerprints](../../versions/lab-v1/approved-verifiers.json)

The three `funded-*` cases use a separate graph actually mined on isolated regtest. Their exact inclusion paths show 3, 2 and 1 confirmations at the archived tip. The node observed the selected merge and next outputs spent and the selected final output unspent at that tip. The offline verifier reports current spend status as unknown. [Funded proof fixtures](../../versions/lab-v1/exact-bn/) · [Inclusion checks](../../versions/lab-v1/exact-inclusions/checked.json) · [Node observations](../../versions/lab-v1/exact-acceptance.json)

## Build and replay

Run from `projects/spv-token/research/phase1-provenance` with Go 1.26.8 and Python 3. The public checkout supports the isolated build and compact key-hash test. Allocate a new scratch root per run. Future BN setup belongs under this lane's `setup/`, and any new transaction packets or proofs belong under `artifacts/`.

```sh
set -eu
lane_dir=$(mktemp -d "${TMPDIR:-/tmp}/spv-bn254-p22.XXXXXX")
mkdir "$lane_dir/tmp" "$lane_dir/bin" "$lane_dir/setup" "$lane_dir/artifacts"
export TMPDIR="$lane_dir/tmp" GOCACHE="$lane_dir/go-cache"
(cd flat && go test -buildvcs=false -mod=readonly -run '^TestBNRepeatKeyHash$' .)
(cd flat && go build -buildvcs=false -mod=readonly -o "$lane_dir/bin/bn254-verifier" .)
```

The exact historical proof replay also needs the authorized local `spv-token-provenance.bundle`, which supplies the case-pinned test VKs. Those keys are absent from the public checkout. Set `SPV_PROVENANCE_BUNDLE` to the absolute bundle path and continue in the same shell. This runs only the six BN254 payment cases and checks archived inclusion for the funded ones.

```sh
git clone -q -b research/spv-provenance "${SPV_PROVENANCE_BUNDLE:?set the absolute bundle path}" "$lane_dir/archive"
test "$(git -C "$lane_dir/archive" rev-parse HEAD)" = 7535ed60209091fb0a4c0dcbb0a471590af5492d
(
  cd "$lane_dir/archive/projects/spv-token-provenance-lab"
  python3 replay_cold.py --verifier "$lane_dir/bin/bn254-verifier" --inclusion \
    recursive-merge recursive-next recursive-roll funded-merge funded-next funded-roll
) > "$lane_dir/artifacts/cold.jsonl"
```

## Stage 2 acceptance boundary

Use a new approved profile whose fixed repeat VK accepts two consecutive spends after a merge of previously transferred outputs. Pin that VK before proving and verify each predecessor inside its successor. Compatibility with the historical bootstrap VK is a separate claim and requires its own transition test. The existing repeated-VK fixture starts from the fixed two-mint merge. It requires different producer txids, so same-transaction sibling inputs are outside its accepted shape. The original bundle contains the signed fixtures in `versions/lab-v1/{reference,extension,exact-regtest}.json`.

Cover two genuinely independent transfer histories. For overlapping histories, allow a shared ancestor when the selected inputs are distinct and the histories agree on spends. Check chain selection or another explicitly authenticated conflict rule. For two outputs of the same transaction, check both positions and values independently if the profile supports them. Otherwise record the shape as unsupported. Reject an exact duplicate `txid:vout` regardless of the supplied receipts. Inclusion and unspentness are independent acceptance checks. These Stage 2 cases have no results in this lane yet.
