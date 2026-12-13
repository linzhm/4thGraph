# Single-token archived payments: develop review slice

This **archive-only candidate** is based on `spv-token/develop` `0c5e928f4519418291e022b5456f40e7409a0b70`. It imports the public `closed-single-v014-cofactor-regtest` files byte-for-byte from #148's immutable commit `7112c52ccdc38f6530b02f66cdb0e220a50e0c37` (still an ancestor of reviewed head `a707d4b8d4192a8d7d3915fd585d06be91fd9a42`). The compressed packets SHA-256 is `12ddb7b0c1e443f90693c6ce2d3b40e92cfd22efbd824fcf09958e47b106009a`. No proving key or private key is included. This candidate does **not** implement the complete #148 source path, issue new coins or claim the policy has been recompiled; the immutable original commit remains the reference for that work.

`reference/replay_single_archive.py` verifies the archive hashes, pinned recipient tip, existing regtest header and Merkle inclusion checks, actual ordered parent txid/vout and temporal order, both exact payment txids and sizes, and uses the already present `shared.chain_gang` adapter to execute all three inputs against actual archived parent scripts. It requires pinned chain-gang `74676b9c002c452e7f21a9ed9265f4972bef03f6`. It checks Script on historical bytes: it does not independently validate the application's creation policy, current unspentness, newly compiled Forth, or an actual new node run.

```sh
export PYTHONPATH=.:projects/spv-token/reference:projects/spv-token/recursion:projects/groth16/reference
python3 projects/spv-token/reference/replay_single_archive.py
python3 -m unittest -v test_single_archive_replay
```

On the reviewed local machine both commands passed. The first payment is `0404c1511755c21bdaeef9ddfe373d82ffa9b783ed97e17b0c164ed40eb1b258:1`; the second actually consumes that precise outpoint at vin 2 and produces `0dc5fa6a4bc9844f834492af312a1aa75231d6e91473d247ffaf407e21b56f35:1`. Each measured bundle is 1,454 B companion funding + 256,771 B verifier funding + 139,746 B settlement = 397,971 B. Two local tests pass, including rejection of a modified archive digest. Original BSV Node 1.2.3 inclusion data are archival, not newly observed node acceptance.

For the separate pinned Forth reconstruction regression, see [Rebuild the Forth parts](forth-archive-replay.md).

## Dependency and landing decision

The #148 live PR diff contains 53 files and more than 6,500 added lines. Its original `run_closed_single.py --replay` executes successfully against the pinned 71774e9 4thGraph compiler and the original archives. Its top-level import trace, however, reaches the inventory, route-D, batch and witness/Metal modules as well as the shared Groth16 compiler, `fourthgraph_verifier`, packet codecs and parent-opening components. Those imports are **runtime loader dependencies of that entry**, not evidence that every imported experimental route belongs in the 1→1 contract. The raw archive replay above establishes a smaller review boundary; it cannot replace the full policy/source replay. A follow-up would first isolate those imports and demonstrate the same creation-policy authentication, Forth-produced scripts, proof packets and recipient replay, with independent tests for every shared compiler change. Until then the 53-file PR is not recommended for an unqualified merge as a narrowly scoped archive-only change.

#152's reusable linker targets `src/fourthgraph/compiler` and related workflow modules, which do not exist on the develop baseline. #153's source and tests depend on that compiler, and its observed graph differs by 513 ahead / 2 behind. Retargeting either would import unrelated main history; identify and review a portable compiler base or develop-specific dependency closure first. #154's finite Lean proof is separable as a later develop-based commit; it is an abstract invariant and does not prove the scripts. Do not apply the old Forth migration and Lean as if lifecycle acceptance had occurred.

Before any move to main, independently accept a single compatible policy end-to-end: issuance including split batches; consolidation, send and receive; burn; rejection of unauthorized actual inputs; proof continuity; exact assembled bytes; and full independent replay and isolated regtest. External reserve release and live status remain separate evidence. These two 1→1 historical spends are not that lifecycle.
