# Charter standalone integration preview

[简体中文](charter-integration.zh-CN.md)

4thGraph can rebuild Charter's standalone CLI from one pinned checkout without restoring the legacy root SDK. The Charter source and archived Two-Slot fixture remain on [Charter's integration branch](https://github.com/linzhm/4thGraph/tree/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token). This entry does not install a native Foundry adapter or change any protocol rules.

## Rebuild offline

Use Git and Python 3.12 or later. Provision a local checkout containing commit `7c5a07f1fd88e94d98b27e783152ace9198f42f6`. From the current 4thGraph checkout:

```sh
python3 tools/build_charter.py --source-repo /path/to/charter-checkout --output ./charter-cli
./charter-cli --help
```

The builder reads committed files only, leaves both checkouts untouched, and creates the executable only after matching SHA-256 `25424533d3e2b3e5cfdb868636f7e2e36579cfdcfc2bb161cd58b309eff82a40`. An existing output is never overwritten. Matching bytes reproduce the reviewed package, not a fresh proof or a network settlement.

For an offline inclusion check, use the [pinned Testnet probe](https://github.com/linzhm/4thGraph/blob/7c5a07f1fd88e94d98b27e783152ace9198f42f6/projects/spv-token/README.md#verify-the-chronicle-testnet-coinbase-offline). The lifecycle demo additionally requires Charter's pinned Script engine. The Forth source review [#359](https://github.com/linzhm/4thGraph/pull/359), native Foundry integration, and funded public Testnet acceptance are separate.
