# Namespace source preview

[简体中文](README.zh-CN.md) · [Architecture](architecture.md) · [Delivery inventory](delivery.json)

Namespace leases names on BSV and lets readers verify records against a
Lease. **Isolated regtest only.** The [version index](https://github.com/linzhm/4thGraph/blob/5155f462c3f1d44659e31eb894204d23801ae111/projects/namespace/versions/index.json)
has no current release. This preview supplies source references and guidance.
It ships no approved binaries. Use no real funds or production keys.

## Verify the source

The five files in the inventory are the proposed reader directory. Obtain
the [full repository](https://github.com/linzhm/4thGraph/tree/5155f462c3f1d44659e31eb894204d23801ae111)
with Git history and compare the revision with an independently accepted
source. Require all checks below to succeed.

This `release/` directory accompanies the preview and is absent from the
pinned source tree. Keep these instructions open separately. Run the commands
from the root of a separate clean clone. The first command detaches HEAD
at the source snapshot even if the default branch has advanced.

```sh
git checkout --detach 5155f462c3f1d44659e31eb894204d23801ae111 &&
test "$(git rev-parse HEAD)" = 5155f462c3f1d44659e31eb894204d23801ae111 &&
test "$(git rev-parse HEAD:projects/namespace)" = f3c5ea4bed0ab8518cbc3eb9865b96936e0c55bf &&
git cat-file -e '5ab83547dbf0ff930943b916a921c0287ef5837a^{commit}' &&
python3 projects/namespace/verify_source.py
```

The last check covers imported files and listed adaptations. The direct
Forth snapshot has its own hashes and no original commit attribution.
Neither check approves a wallet operation.

## Use the source

**Builder compatibility.** The three builders cannot run as one pipeline.
`character-path.wasm` produces the legacy fixed-slot `root.fth` fixture's
20,000 sat `Free`. The `OPEN` path in `direct-fixed.wasm` requires a
22,000 sat direct-pay `Free` with a different locking script and chain
configuration. It rejects the legacy output. A separate Path package
configured for the direct-pay policy is required and is absent here.
The Lease template from `direct-fixed.wasm` matches `direct-lease.wasm`.

With Python, Go and the pinned packager available, use a builder from
`delivery.json` at the repository root. For example, to prepare the auction package:

```sh
out=$(mktemp -d)
python3 projects/namespace/reference/build_direct_fixed.py --fourthgraph . "$out/auction"
```

Keep each generated package with its manifest, module and Script material.
Check the manifest digest against an independent approval and verify the
referenced bytes and policy before use. Stop if approval or evidence is missing.
Retain the repository license. Keep manifest-referenced files such as `cases.json` with the package even though standalone development fixtures stay in the source tree. Keep proof inputs,
commitments and the separately selected chain view available for verification.
A future version needs its own version manifest, artifact hashes and reproducible
verification instructions before distribution.
