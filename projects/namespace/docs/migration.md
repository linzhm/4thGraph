# Namespace reference scope and provenance

Use this experimental fixed-slot reference to replay name allocation through Root and Free, a paired BID and SETTLE, and subsequent Lease updates, transfers, and renewals. The reference originated in YNS and was imported into 4thGraph. [YNS #42](https://github.com/linzhm/YNS/issues/42) · [4thGraph #363](https://github.com/linzhm/4thGraph/issues/363)

The source baseline is YNS commit `3ae68a1cf77530f5b390e14b75e71d191c714d40`. Five Forth files retain their original bytes. `source-sha256.json` records the retained file locations and digests for the original and adapted files. Run `python3 projects/namespace/verify_source.py` to reproduce the retained digests. The source tree at that commit did not contain a LICENSE, COPYING, or NOTICE file.

Use the previous node receipt to replay the archived auction, and use the synthetic transactions from the prior offline run to replay Lease owner operations. Both fixtures let you reproduce complete transactions and witnesses. Establish historical confirmation and current unspent status from the selected chain view.

This fixture sets a 10% raise, fixed prices and heights, and an absolute locktime that sets the earliest settlement point. The reference host applies the renewal expiry rule. A strict on-chain deadline, dynamic deadlines, reclaim, source provenance, Zone and service integration, production wallet integration, and the full live-node lifecycle remain open for this reference. Fixture keys are public and deterministic. Use an external signer for production signing. [YNS #42](https://github.com/linzhm/YNS/issues/42)

The build and replay guide describes the fixed-slot reference's supported ABI and the outcome of each fixture. [Build and replay](reproduction.md)
