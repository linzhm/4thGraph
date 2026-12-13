# Signed Zone supersession observer (experimental)

This opt-in maintenance adapter helps a publisher establish that its original
outbox target served a later valid Zone archive. It does not add requests to
ordinary resolution and does not prove that the observed Zone is current.

`SupersessionObserver(outbox=..., authority=..., authorization=..., wasm=...,
utc=..., factories={origin: session_factory})` fixes the approved scope, view,
clock source and destinations at construction. `observe(publication_id)` has no
scope, destination, chain-view, key, URL or receipt argument. The destination
is the operation's persisted baseline source and must be in the host allowlist.
An operation needs an exact signed archive and baseline for the same authority.

Each host factory returns a context-managed session with `send(origin, question)`
for the two BRC-24 lookups and `attest(origin, reference, raw)` for the same
session. The host **must** verify the actual peer identity against that approved
origin, and that the authenticated inventory and archive replies bind the given
reference and exact raw bytes. It returns a small, nonempty JSON dictionary as
local observation metadata, or raises. The adapter calls it again at the outbox
authentication boundary. The session is trusted infrastructure, not arbitrary
UI input or a server's self-asserted identity; this module does not implement
TLS, remote authentication, or portable signed receipts. Local loopback can be
used as a controlled test fixture and does not attest an Internet peer.
The host must also enforce bounded wire and decoded response sizes **before**
JSON parsing, and connection/read deadlines; these are prerequisites, not
provided by this adapter. The archive check runs after `send` returns and is not
an end-to-end memory or network bound. In particular, the current
`loopback_lookup` uses subprocess `capture_output` without a total response
byte limit, so it is appropriate only for a controlled local demonstration.
Avoid placing secrets or personal data in observation metadata: it is persisted.

The adapter checks the original archive and its complete records against the
persisted intent, using the original snapshot's `not_before` for historical
verification. It verifies the new archive and complete records using the host's
independently chosen UTC interval and Authority, binds its exact bytes to the
inventory reference and approved view, and delegates strictly increasing
sequence and atomic durable evidence storage to the outbox. The current Overlay
API caps raw archives at 700 KiB; bigger outbox archives cannot be fetched here.
The `utc()` callback returns `(low, high)` at validation time; the host must
ensure its clock and view are appropriately fresh and handle reorgs separately.

A committed observation is returned on retry as `historical_observation` with
`verification: integrity_only`, with no network access. It says the stored bytes
and bindings are locally intact, not that the target currently offers them or
that historical channel authentication was independently replayed. A failed or
lost response before commit can be retried; after commit use the operation ID to
read history. Different later versions do not replace the retained observation.
An in-flight delivery may still complete; its delivery receipt is separate. The
outbox does not delete either archive. A source rollback, later update or reorg
cannot be ruled out by the prior observation.

Tests in `tests/test_supersession_observer.py` exercise the real signer, signed
Zone validation and local store with a fake SMT and a controlled in-process
transport. One localhost HTTP fixture separately enforces a response byte limit
before parsing and a socket timeout, including rejecting an oversized reply;
it is a test of that fixture rather than a reusable production transport. These
tests do not validate real WASM, an authenticated remote channel, BSV
node behavior or runtime deployment. A separate [real-node regtest](supersession-observer-regtest.md)
uses actual WASM and local BRC-24 services; its loopback identity and rollback
checks are controlled fixtures. Remote authentication, actual chain reorgs and
cross-operator acceptance remain open.
