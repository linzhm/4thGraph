# Foundry transaction and recursive proof acceptance

Foundry supplies common scenario definitions and assertions for separately supplied Charter and Coloroot implementations. Each protocol supplies its own locally approved artifact, profile, issuance anchor, transaction builder, outputs and evidence. Synthetic Test Kit transactions exercise the test machinery only. Their byte counts are not costs for either protocol.

## Scenarios

Use equivalent business payloads and the same stated funding and fee assumptions across each comparison. Preserve the exact input outpoints, outputs, participant contributions, transaction bytes, profile and artifact digests. Record ordinary funding separately from token inputs. Where an identical UTXO starting point is required, run that comparison within the same protocol using the same actual parent output.

| Scenario | Required acceptance |
| --- | --- |
| Issue | Check issuer authorization, pinned anchor, actual output, amount and delivered reusable proof. |
| 1 → 1 | Check the direct parent, consumed outpoint, conservation and a reusable new proof. This is the cost baseline. |
| 1 → 2 | Each recipient checks its own vout and quantity using the same delivered proof. Each can subsequently spend using that proof. Compare added output costs against 1 → 1. |
| 2 → 1 | Two different parents are checked against the respective consumed outpoints, and the total is conserved. Compare added input costs against 1 → 1. |
| 2 → 2 | Participants contribute to a single candidate. Check both direct parent bindings, both outputs and their independent continuation. |
| 4 → 4 | Four input owners contribute to one frozen candidate. Check all input and output bindings, conservation and each recipient's continuation. An adapter that cannot cover all inputs reports unsupported. |
| m → n | Use the same construction contract and report the actual adapter's supported limits. |
| Burn | Check the direct parent, authorization, burned units and any token change output. |

The synthetic freeze step checks fixture metadata for predecessor output coverage before constructing its candidate. On the protocol path, the adapter checks actual predecessor evidence under its own rules. Script verification is a separate acceptance result.

## Recursive acceptance

A recipient receives the actual raw transaction, one proof actually delivered by that transaction and the selected vout. Under pinned verification rules, check the issuance anchor, selected output and quantity. Report inclusion and current unspent status separately.

For different-parent 2 → 2, check each direct parent's delivered proof against its corresponding actual consumed outpoint and generate one proof reusable by the next recipient. For 1 → 2, both recipients use the same delivered proof with their own vout and independently continue.

For the third-transaction test, start a fresh process with fixed public parameters, the third raw transaction, its actually delivered proof and selected vout. Supply the next transaction intent or candidate. If it spends other token inputs, supply the direct parent transaction and delivered proof for each such input. Generate a successor proof and verify that it can itself be consumed by the next hop. Record input materials and reject reliance on earlier ancestors or undelivered internal receipts. Verification without continuation leaves continuation not_run.

## Measurements and states

Record raw proof bytes, complete settlement bytes, validator preparation and supplemental transaction bytes, one-time deployment, amortized per-transaction bytes over at least six slots, additional cold-wallet off-chain bytes, proving time and verification time. Count each preparation and payment transaction once, including any previous bytes embedded in the payment. Do not count proof bytes twice. Record toolchain, hardware, sample count and phase. Unsigned candidate bytes and simulated timings do not establish protocol cost.

Report adapter-level pass, unsupported, adapter_not_provided or infrastructure_error. Use not_run for individual stages whose prerequisites are absent. Pin each real adapter and compare against independently approved native expectations. A scenario construction result alone does not establish either protocol's transaction, proof or Script acceptance.

## Current handoff

After the loaded adapter matches the approved `AdapterPin`, read `adapter.transaction_methods` for the sorted, unique IDs of registered actions among `issue`, `transfer`, `freeze`, `unfreeze`, `burn` and `seize`. The read-only tuple excludes lock construction, recognition, receipt validation and verification. PELS Counter exposes `("transfer",)` for both phases mapped to its native `advance` method. Check `adapter.capabilities` for specific phases. Listing an action grants no authorization.

Charter's published Two-Slot adapter exposes build_lock and recognize against a pinned static regtest archive. It does not expose the transfer preparation and recursive continuation needed for this matrix. Its own script and transaction representations must be retained and conversion between distinct Output classes checked by bytes. The archive is not a public-network profile. On charter/dev commit `7c5a07f1fd88e94d98b27e783152ace9198f42f6`, the pinned archive's native build and recognize responses matched their independent expected output offline; transfer/prepare returned UnsupportedCapability. The archive SHA-256 is `23cc1864a2e46a2fcbe0729bccc235016e898c96596b4f83b4c39c39eca06c94` and selected TxOut SHA-256 is `9361865384d24b8062c1b8a4dde8011ff88b733952bf50ef2636ad866a24f499`.

Coloroot's original CR03 artifact is not available in the published source. Its published recursive experiment is a separate synthetic candidate and has not passed recursive continuation. The real adapter remains adapter_not_provided pending its approved original artifact, issuer transaction and independent expected outputs.

## Running the synthetic checks

From the repository root run `PYTHONPATH=src:. python3 -B shared/sdk/tests/foundry_transactions.py` and `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:. python3 -m unittest discover -s shared/sdk/tests -v`. Token quantities and output coverage are fixture metadata, and inert placeholder locks do not encode protocol amounts. Parent raw transactions reused across shapes may have different fixture quantities.

Both entry points check that participants have unique identifiers, token slot indexes are contiguous, and integer token units balance. With an adapter supplied, `run_protocol_case` reports `invalid_scenario` before building a request when a case fails those checks. It passes the operation, amounts in slot order, and each participant's input and output slots to the protocol-owned builder. That builder supplies the actual transactions and protocol evidence. The runner returns `result_returned` with the original native result for the caller to check against its acceptance criteria. The Charter Two-Slot cross-check reported `unsupported` for transfer/prepare. An absent adapter reports `adapter_not_provided`.

For larger synthetic shapes, pass a budget in satoshis with `freeze(scenario, sponsor_sats=...)`. The candidate and its measurements record that amount. The default uses 1,000,000 satoshis and a fixed fee of 500 satoshis. Compare synthetic sizes using the same budget and fee.
