<!-- Generated from manifest.yaml with Copier. -->

# SPV Token

[简体中文](README.zh-CN.md) · [4thGraph](../../README.md) · [Project index](../README.md)

## Developer resources

Design for independently built token actions, reusable transaction transitions and recipient verification; no application release is selected.

[Algorithm and execution](#algorithm-and-execution) · [Reproduce the checks](#reproduce-the-checks)

| Entry point | Purpose |
| --- | --- |
| `companion-witness-parts` | Forth builds the archived companion decoder, witness tail and a literal-only encoding base case; full plan generation remains missing. |
| `verifier-unlock` | Forth verifier-input unlock for fixed proof, public input and context fields; no proof generation. |
| `holder-unlock` | Forth holder-input unlock for fixed archival fields; external signatures are supplied by the host. |
| `verifier-wrapper` | A single Forth build of the complete verifier matches both archived single-token locks. |
| `companion-lock` | Forth companion constructor for the archived insert layout, byte-matched to two test fixtures. |
| `token-lock` | Forth holder-lock constructor, verified against two archived test fixtures; not a complete token application. |

## Algorithm and execution

This project has experimental byte-matched holder, companion and verifier locks and fixed vin 1/2 witnesses; the complete token application and thin WASM package are not implemented. [Architecture and module boundaries](docs/architecture.en.md) · [Acceptance matrix](docs/acceptance.en.md) · [Evidence index](versions/evidence-2026-11/README.md) · [Security model](docs/security-model.en.md)

Mint, Transfer, and Freeze/Unfreeze have separate planned Forth entries and build outputs; application semantics and CPN SDL must come from .fth, with the Python prototype used only as an independent reference. The first slice requires raw Script byte equality with the pinned single-token baseline. Receive/Verify is a shared read-only capability. A canonical transfer interface is a design goal, not an established compatibility result.

## Reproduce the checks

The holder-lock fixture build and byte comparison are documented in the evidence index; there is no complete application build or replay. The evidence index identifies separate external experiments, their pinned inputs, and the offline replay performed during review. [Acceptance and next checks](docs/acceptance.en.md)

## Developer and wallet integration

A future application build will orchestrate independently compiled module packages. Hosts retain keys, sign, and supply chain data; proof services provide verifiable evidence, not approval booleans.
