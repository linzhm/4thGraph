# One synthetic CCTP-style cycle

Run from the repository root with Python 3.11+ and a fresh temporary directory.

```sh
export PYTHONPATH=src:.
demo=sdk/interop/foundry-app
db=$(mktemp -d)/cycle.sqlite
for step in deposit issue issue burn release release; do
  python3 -B "$demo/cctp_cycle.py" "$db" "$step"
done
python3 -B "$demo/test_cctp_cycle.py"
```

Each invocation advances through the named stage in one local SQLite transaction.
One database represents one fixed scenario. The reserve table records the accepted
test deposit and release. The token table records the SDK fixture's issue and
burn bytes, effects, receipts and change plan. A retry reads committed steps
under a write lock. A failed invocation rolls back its new entries.
The exact local allowlist stands in for source finality and release authorization.
Try overriding either JSON payload with --deposit or --release to test rejection.

| Stage | Reserve | Outstanding | Pending |
|---|---:|---:|---:|
| Deposit | 100 | 0 | 100 to issue |
| Issue | 100 | 100 | 0 |
| Partial burn | 100 | 60 | 40 to release |
| Release | 60 | 60 | 0 |

The trusted local database and side-effect-free fixture share an atomic boundary.
No distributed exactly-once guarantee follows from this. The fixture outputs are
unspendable. Recognition, quantity checking and a receipt preparation plan leave
provenance, inclusion and spend status unknown. Real signed settlement and usable
change require #376. This example has no Circle or external reserve integration.

## Two burns and independent request references

Start with a fresh fixture database using the setup above. After release, run

```sh
python3 -B "$demo/cctp_cycle.py" "$db" burn2
python3 -B "$demo/cctp_cycle.py" "$db" release2
```

The second burn takes the first 60-unit remainder, burns another 40 and leaves
20. Pending reserve is 40 until the second release. Both balances then equal 20.
The process test retries each event with new references after reopening SQLite.

The trusted synthetic source fixes the network, asset and approved rules.
Each checked transaction has one aggregate burn at ordinal zero. Its raw txid
and that ordinal identify the event within this scope. A protocol supporting
several events must supply its verified event identifiers. Request references
bind immutable payloads separately. Neither the client reference nor the change
output authorizes a release. Only the local fixture shares this SQLite commit.
