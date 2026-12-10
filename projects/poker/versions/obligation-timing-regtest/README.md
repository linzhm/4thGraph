# Poker obligation timing on regtest

[Issue #403](https://github.com/linzhm/4thGraph/issues/403) · [Baseline](../../docs/baseline.md)

The [offline replay for #418](../../reference/active-duty-window/README.md) uses these archived transactions as timing controls and evaluates the separate coinbase-maturity candidate.

Run the following from the repository root on Apple Container with the pinned Bitcoin SV image available.

```sh
out=$(mktemp -d)
uv run --no-project --python 3.14 --with cryptography==50.0.0 python projects/poker/reference/check_obligation_window.py "$out"
```

The three experiments use separate Bitcoin SV v1.2.3 regtest nodes, the pinned OCI reference, and the binary SHA-256 recorded in each receipt. The nodes are offline and have the wallet disabled. No application service, relay, external clock or oracle participates.

| Check | Observed result |
| --- | --- |
| [Setup race](setup-race.json) | Fund confirmed at 102. Early activation and refund were excluded before their locktimes. One pre-signed activation with locktime 105 still won at 109, when its refund with locktime 108 had become eligible. Another refund won at 110. On each already-spent outpoint the competing transaction had missing inputs. A separate cancellation at 111 invalidated its unpublished Fund. |
| [Late parent](late-parent.json) | Fund confirmed at 102. The Fold that established the next obligation and its mature Default both confirmed in block 106. The observed block window was zero. |
| [Relative sequence control](relative-window.json) | Version 2, sequence 5 and locktime 0 still permitted a signed child in the same block as its parent at 102. This uses ordinary P2PKH to isolate the chain rule from Poker proof validation. |
| [Competition and reorg](relative-window.json) | A competing spend was rejected with `txn-mempool-conflict`. Invalidation of the confirmed response's block restored the 90,000 sat outpoint in the chain view. Reconfirmation consumed it in a different block. |

Absolute locktime supplies a lower inclusion bound. It leaves a previously authorized activation eligible after the refund matures. The sequence control rules out assuming a five-block relative delay in this node profile. These observations agree with the rule surface for post-Genesis outputs in the [Genesis specification](https://github.com/bitcoin-sv-specs/protocol/blob/master/updates/genesis-spec.md).

## Acceptance status

A candidate must prove that the current responsibility and required data became publicly available and then allow the entire response window before enforcing a deduction. Authenticating a transaction preimage proves properties of the spending transaction. Authenticating a header and Merkle path proves inclusion on the supplied branch. A design that uses either for timing also needs to show how the enforceable window relates to the actual active chain under delayed inclusion and reorg.

The safe client behavior for the tested profile is to report the setup race by the confirmed spent outpoint and keep the timeout path unavailable for a funded release. A mempool reply or local timer alone cannot release sensitive material or authorize a deduction. A block-based window needs a separate availability and confirmation assumption for the required information and transaction relay.

**BLOCKED** for a publicly authenticated usable response window. **NOT RUN** for network partition, extended block production outage, and fee unavailability against a replacement candidate. This experiment checks rapid inclusion and local chain rollback. A funded six-peer timeout remains gated on an enforceable replacement.
