# Online view policy primitive (experimental)

`python/yns_online_policy.py` is a host-side policy primitive. The experimental
`bsv_online_admission.admit_one` combines it with persistent watermarks for one
already-verified candidate in one host process. `YnsClient.resolve` is
an explicit experimental path that uses the actual Overlay discovery,
record retrieval and signature verification to collect candidates, then performs
guarded multi-candidate admission. The product `resolve` method requires the constructor-bound policy. The four-role
demo's visitor lookup and server record inspection use `resolve` with a frozen simulated clock and
selected regtest view; it is not a live clock or chain selector. Live host selection and reorg semantics remain to be validated.

The single-host contract requires all view changes and watermark writers to use
the same policy object. **Sharing a policy does not share observed snapshot
sequences:** clients that need one anti-rollback knowledge domain must use the
same durable watermark database or synchronize verified evidence themselves.
Clients with different databases may simultaneously accept different versions
even under the same approved policy and view. Direct watermark writes, another
process, or a separate policy object can invalidate that serialization. The host supplies approved view,
authenticated chain authority, conservative clock callbacks and allowed origins;
none of those may be chosen by an untrusted lookup request or index. Each client
must bind its shared `online_policy` at construction. Calling `invalidate_outpoint` revokes that shared
policy, clears its local caches, and forces all clients using the policy to wait
for a newly approved view. The broad revocation is conservative: even unrelated
names sharing the policy temporarily lose availability. A host handling an
external invalidation can also directly revoke the shared policy.

The online signed-answer cache is bounded to 128 entries and uses the existing
record-cache machinery with the policy's monotonic clock. A successful cold request can also retain its
fully verified authority, tied to the complete copied chain configuration,
namespace apex, policy instance and approval generation. A warm request can
therefore avoid both route and record fetches. The final cache read checks the
exact entry, persisted watermark, UTC interval, approved view and precise
original deadline; the returned TTL is rounded down. `refresh` and
`compare_sources` bypass both online caches. Only a fresh network proof followed
by guarded admission can establish a new TTL, including for an unchanged digest;
a cache hit never renews it. On-chain Zone answers and authenticated record absences use a separate bounded cache tied to the same ticket, exact authority and parent/child outpoints.
The view age is not a transport deadline and cannot interrupt a blocked `send`
or discovery callback. The host must separately impose connection/read/overall
deadlines and bound wire and decoded response sizes before parsing.

With source comparison, verified candidates are admitted together: the highest
sequence is selected within one SQLite transaction; distinct signed digests at
the highest sequence quarantine that sequence. Without comparison the first
eligible source is sufficient, but a source older than a known watermark is
skipped, and an admission race gets one all-source retry. Thus absence of a later
snapshot from the chosen source still cannot prove that it does not exist.
The final reply is gated on a same-policy-lock watermark read and a fresh UTC and
view check. Its TTL is rounded down and capped by the signed validity, elapsed
lookup time, host cache policy and remaining view age. These boundaries do not
establish the latest BSV chain tip.

When a highest candidate expires during retrieval, the whole lookup fails; it
does not fall back in that lookup. Candidate verification alone does not persist
an observation: if that candidate never reaches admission, a later lookup may
still accept an older version when no higher durable watermark existed. Durable
historical observations and their reorg/view semantics are not yet designed.
Similarly, if two different signed digests at one sequence were verified during
retrieval but one expires before admission, the query fails without recording
the conflict; a later lookup offering only the other may succeed. Only a
conflict that reached guarded admission is durably quarantined.

The host independently selects and authenticates the BSV network, namespace
root, rule digest, and exact block hash and height. A `ViewBinding` holds those
values; `OnlinePolicy.approve` is a host action, not a network proof. It records
an age using a process-local monotonic clock. Re-approval, including the same
block, starts a new generation. The host must obtain fresh selection evidence
before re-approving; this primitive cannot detect a host re-approving an old
chain tip.

The host provides a UTC interval callback, maximum width and a local monotonic
clock. Monotonic time is sampled before and after the UTC callback, and the
elapsed time is added conservatively to the UTC upper bound. Each reading must
fit the configured width and be consistent with the
first trusted interval and elapsed monotonic time within a configured slack;
frequent reads cannot reset that baseline and conceal cumulative drift. An
invalid callback, backward monotonic clock, excessive UTC jump or prolonged
frozen UTC latches the policy closed. A new process starts without an approved
view; monotonic timestamps are not persisted across process restarts. Creating
a new policy is a host decision to re-establish clock trust, not an automatic
recovery or proof that UTC is correct. An attacker controlling both callbacks
can still supply mutually consistent false time.

`begin(binding)` returns a ticket and the host UTC bounds after checking the
approved view and its age. `finish(ticket)` checks the same approval generation,
view age and clock again. A same-height reorg, revocation or replacement during
work invalidates the ticket. Tickets are bound to their policy instance and are
process-local bookkeeping, not signed capabilities or client-supplied
authentication. Clock callbacks cannot re-enter policy operations. `finish` is
only an observation: a later view
change can occur immediately after it. It does not itself make cache writes,
durable watermark updates or publishing an answer atomic. Historical verification is a separate, side-effect-free operation; evidence
verification alone does not advance online watermarks.

`check_signed_lookup` verifies a signature, policy and record path without
watermark writes. `admit_one` accepts one such internal candidate, checks its
immutable Authority against the approved view, and holds the owning policy's
lock while its SQLite watermark transaction checks view and UTC before and
after the update. A failed final check rolls back that transaction. The validity
check covers the signed interval at admission, not an independent time source.
Candidates and authority are internal host objects, not authenticated input
from a client. `SignedAnswer` and `Authority` are publicly constructible, so
their Python types do not prove verification. An external or deserialized
candidate must be verified again.

SQLite commit itself can block past a view deadline or signed UTC expiry. A
post-commit recheck raises `PostAdmissionUncertain` instead of authorizing a
response if that happens; its `ordering_status` reports the action's result.
The transaction may already have committed and cannot be rolled back after the
fact. Such a watermark is a past observation of a signature checked under the
then-approved view, not proof of currentness. Reusing that scope remains
conservative against rollback but can suppress an older still-valid answer or
retain a same-sequence conflict on another view, reducing availability. The
scope includes network, root, rules, child control outpoint and policy, but not
parent outpoint or selected block. Reorg behavior, reconciliation and an
appropriate distinction between historical and online observations must be
resolved before production integration; never silently clear a higher watermark to make
an answer work. If SQLite raises during commit, its result may be uncertain;
re-read persisted state rather than claiming rollback.

The explicit `resolve` path selects among its verified sources and
checks the committed watermark again under the same policy lock before it
returns an answer or stores the cache. In-memory cache and nameserver entries must never upgrade evidence
to a different view; confirmed parent/child spends require invalidation and
re-verification. A committed watermark can be superseded immediately after the
final check; the result describes the selected state at that check, not an
eternal latest state.

The lock above must cover *all* view updates for that resolver, including the
host's actual selection source. Existing `role_demo_update.py` `flock` covers
the local publisher, not resolver view changes; `SnapshotWatermarks.observe`
serializes SQLite sequence updates but stores no view generation. Neither is a
shared view-and-watermark commit boundary. A Python lock is limited to the one
process that owns it. Cross-process admission requires a common authoritative
generation and watermark transaction, or a single host service that performs
both actions; a file change or SIGHUP alone does not supply that guarantee.

Within one process the acquisition order is policy → client → short record
cache / SQLite operations. Admission acquires the client lock before starting a
SQLite write; no DB write transaction waits for the client/cache lock. Network,
WASM and discovery callbacks run without those locks. Invalidation increments a
client generation under its short lock, releases it, then revokes the shared
policy and invalidates NS/legacy caches. Clock callbacks must not re-enter policy
or the same guarded client; attempted reentry fails closed even when swallowed.
NS proof verification happens outside the NS cache lock and may populate it only
if no invalidation occurred in the meantime.

Historical evidence verification should be a separate, clearly labeled mode,
with no online-current claim or mutation of online watermarks. A signature and
validity interval alone do not establish that an off-chain snapshot existed at
the historical block or historical UTC time. A reorg requires the host to
select the new branch and independently verify authority on it; height alone
does not authenticate ancestry. A retained watermark applies to its exact signed
scope, not as proof that all sources disclosed their latest snapshot.

This primitive cannot establish global chain freshness, select a best chain,
detect joint omission by indexes, authenticate time, or solve cross-operator
transport. Unit tests use controlled clocks and synthetic bindings; a separate
Apple Container regtest uses real node/Zone WASM and three local Overlay
processes with a fixed simulated UTC and tick. Actual chain reorganization,
real clocks and independent network operator integration remain open.
