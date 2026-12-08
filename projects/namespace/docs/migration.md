# Namespace reference scope and provenance

This experimental fixed-slot reference originated in [YNS #42](https://github.com/linzhm/YNS/issues/42) and was brought into 4thGraph by [#363](https://github.com/linzhm/4thGraph/issues/363). The original source baseline is YNS commit `3ae68a1cf77530f5b390e14b75e71d191c714d40`. Five Forth files retain their original bytes. `source-sha256.json` records the source digests, retained file locations, and adapted file digests; `python3 projects/namespace/verify_source.py` verifies the retained files. The source tree at that commit did not contain a LICENSE, COPYING, or NOTICE file.

The project provides Root/Free, paired BID/SETTLE and persistent Lease fixed-slot fixtures. A previous node receipt and separate synthetic Lease transactions are retained to compare complete transaction and witness bytes. The synthetic Lease fixture was derived from the prior offline reference run; it is not evidence of node confirmation. Receipt hashes and supplied previous outputs do not establish historical confirmation or current unspent status.

The 10% raise, prices, and heights are fixture policy, not a complete namespace protocol. The absolute locktime establishes the earliest settlement point, not a strict bidding deadline; a host-side expiry check does not itself enforce a strict on-chain renewal deadline. Dynamic deadlines, reclaim, source provenance, Zone and service integration, real wallet acceptance, and complete real-node lifecycle acceptance remain open under [YNS #42](https://github.com/linzhm/YNS/issues/42). Test keys are public and deterministic; production signing must use an external signer.

Use the [build and replay guide](reproduction.md) for the sole supported ABI and exact validation scope.
