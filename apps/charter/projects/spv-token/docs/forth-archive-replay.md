# Rebuild the Forth parts of the historical single-token fixture

This narrow regression complements [the archive replay](single-token-archive-replay.md).
It reuses the archives on this branch and the exact Forth fixture source in
[#153](https://github.com/linzhm/4thGraph/pull/153) at
`77c46a1f7ef81f5c9a16ac51d784abea2a16dd66`. It does not import the old branch
history, repeat the fixture storage, or add a new protocol implementation.

Provide a separate clean 4thGraph checkout at
`894f92cf45fafab97e21fb8871789558a0a00aa3` containing the fixture commit.
If needed, fetch that commit in the *compiler* checkout. Install the pinned
chain-gang module (`74676b9c002c452e7f21a9ed9265f4972bef03f6`) in the Python
environment used below. The runner does not fetch, sign, prove or broadcast:

```sh
git -C /path/to/compiler fetch --no-tags origin 77c46a1f7ef81f5c9a16ac51d784abea2a16dd66
python3 projects/spv-token/reference/replay_forth_archive.py --compiler-root /path/to/compiler
```

The test checks the archive file digests, rebuilds holder, companion and
verifier locks and the witnesses for vin 1/2, compares the complete serialized
transactions byte-for-byte, and checks all three inputs for each of two
historical spends with chain-gang. Vin 0, proof and signatures remain archived
inputs. Successful output is a Forth byte-identity and historical Script
replay result only. It does not establish a fresh spend, independent issuance
policy, multi-input/multi-output provenance, current unspentness, or a
complete lifecycle.

中文：复用 develop 的历史包与 #153 的精确 Forth 源码，重建锁与 vin 1/2，
比对两笔完整交易并用 chain-gang 检查。vin 0、证明和签名仍为历史见证；
本次不是新出证、广播或生命周期验收。
