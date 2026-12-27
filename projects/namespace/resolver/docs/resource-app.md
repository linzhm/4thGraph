# Read-only App resources (candidate)

The opt-in [loader](../fourthgraph/namespace/resource_app.mjs) accepts
`yns.4thgraph-project/1` bytes, an independently approved SHA-256, a selected
component name, its Wasm bytes, a live installation-specific grant Map and
an optional preopen descriptor. The host supplies the bytes. No bundle path
is opened here. Keep using call.mjs for existing Apps. No version selection,
MOSAIC pin or funding authority changes.

The proposed component ABI is `yns.application/2`. Keep the /1 module,
entries and packed request/reply conventions. Add a required `resources`
array of flat ASCII names matching `[a-z][a-z0-9_-]{0,63}`, for example
`["base_url","model"]`. A declaration grants nothing. The host alone binds
each allowed name to a synchronous reader returning bytes. Bind readers to
the selected installation's authorized Launcher / RequiredMount 9P handles.
Remove the reader on withdrawal. Never take a host path or grant from the App.
The default map is empty. Use a separate map per installation.

Scan descriptors 3 through 31 with fd_prestat_get and fd_prestat_dir_name
for /resources. This minimal wasi_snapshot_preview1 profile supports
path_open with FD_READ alone and zero other flags and inheriting rights,
fd_read and fd_close on returned files. No other imports are provided.
Each open checks the live map and copies the current bytes. Withdrawal
prevents subsequent opens, including in the same invocation. Open snapshots
and bytes already delivered remain readable. Each call creates a fresh
instance with at most 32 files and 8 MiB of concurrent snapshots.

## Local verification

From projects/namespace/resolver with Rust 1.95 (wasm32-wasip1) and Node 26:

```sh
mkdir -p ../../../workspace/499
rustc +1.95 --target wasm32-wasip1 --crate-type cdylib -O tests/fixtures/resource_guest.rs -o ../../../workspace/499/guest.wasm
node tests/resource_app.mjs
```

The test uses synthetic in-memory readers, two components with identical
declarations, a withdrawal during the second open, and a legacy CLI echo.
It does not exercise resident lifecycle, 9P transport or native Linux.
The synchronous loader needs an external process budget for untrusted
guests. A host event loop cannot interrupt a running synchronous call
to update the map. Production selection and wiring remain separate decisions.
