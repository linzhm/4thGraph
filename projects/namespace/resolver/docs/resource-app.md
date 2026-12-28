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

## Operation requirements (opt-in yns.application/3)

Use the same project schema, separately approved exact manifest digest,
module descriptor, export names and packed bytes. For example, alongside
the component's module descriptor declare these fields:

```json
{
  "abi": "yns.application/3",
  "entries": {"echo": "echo", "probe": "probe"},
  "resources": {"echo": [], "probe": ["base_url", "model"]}
}
```

Every entry names its own export. Require a nonempty entry map and exactly
one array per operation, with distinct names using the /2 spelling above.
An empty array explicitly requires nothing. Before choosing /2 or /3, reject duplicate
schema, components, selected component or selected ABI keys, including
escaped equivalents. Only /3 checks deeper declaration keys for duplicates.
Keep /1 compute and /2 component-wide optional opens unchanged. Older
loaders reject /3. Never retry under an older ABI or infer dependencies
from a historical digest. A changed declaration needs fresh approval.

The selected release's application contract defines what each name means.
Before publication, trusted assembly must match the operation to authorized
resources for this installation and execution. Reject unsupported semantics.
A matching filename or function alone cannot establish that match.
Declarations confer no identity, authority to call, or right to spend.

The loader above implements this check for **read-only snapshots**. Pass a
separate live Map of already authorized readers per installation. Remove
withdrawn bindings. Before every instance (including Wasm start), check
only the selected operation's required readers using local Map lookups.
Missing or non-function bindings fail the call. Preflight performs no
reads, disk or remote probes, or repeated digest checks. Only those names
can be opened. The /2 open-time checks and snapshot lifetime still apply.

The return value is guest output. Neither successful preflight nor output
proves a service ran. Apps and services own request adaptation and evidence
of effects. A host with only this reader cannot publish an operation
requiring external execution on the strength of a reader binding.

The local commands above also exercise /3 declaration failures, isolation,
withdrawal, and a trapping start function to check preflight ordering.

## Private computation inside a native provider

For /3, `call.mjs MANIFEST APPROVED_SHA256 --inspect` validates the same
declarations, module bytes and exports as the reader loader without
instantiation. Inspection alone says nothing about execution eligibility.
Ship resource_app.mjs beside call.mjs for /3.

When an operation needs native request handling, trusted assembly reads
the requirements from the same approved bytes. It independently selects
and authorizes every required node before publication and enforces live
availability at execution. Keep the session private to the provider:

```sh
node fourthgraph/namespace/call.mjs MANIFEST APPROVED_SHA256 --session --compute COMPONENT EXPORT
```

Startup pins a declared /3 export and rejects any module import. Each
existing session frame must repeat that exact pair. A mismatch returns
a frame error. Each computation uses a fresh instance, no host imports,
and the same nonempty 8 MiB request and reply bounds. Supply only the
computation payload. Keep identities, resource handles, grants and
authority outside the payload. Treat returned bytes as untrusted data.
The native provider validates them, executes the effect through the
selected node and reports the actual outcome. Keep process budgets in force.

Ordinary single calls and unrestricted sessions still reject /3. The
fixed session cannot publish an operation, attest a grant or establish
delivery. The local test above models delivery with an in-memory native
sink and verifies withdrawal. It makes no external requests.
