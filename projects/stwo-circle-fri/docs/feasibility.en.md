# Direct Script feasibility at v0.5.0

[简体中文](feasibility.zh-CN.md) · [Project](../README.md) · [v0.5.0 runtime scope](runtime-line.en.md)

## Measured cost and how it scales

The archived fixture pins Stwo 2.3.0 with Circle column log bound 2, log blowup 1, final layer log degree bound 0, fold step 1, one raw query, zero PoW bits and no explicit lifting size. The nominal Stwo expression is `pow_bits + log_blowup_factor × n_queries`, or **1 bit** for this fixture. The opening domain has eight points. Native Stwo deduplicates sampled positions and folds their indices at each FRI layer, so the raw query count can exceed the number of authenticated openings. [Native fixture](../versions/v0.3.0/fixture.json) · [Pinned FRI configuration](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/fri.rs) · [Pinned PCS configuration](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/mod.rs) · [Query deduplication](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/queries.rs)

| Block on the same statement and witness | Archived Script bytes | Fused-addition trial bytes | Scaling |
| --- | ---: | ---: | --- |
| Fixed opening layout, one PCS answer and two FRI folds (v0.3.0) | 291,730 | 260,987 | Per separately emitted query path. Includes some fixed glue and specialized constants. |
| Circle commitment mix and challenge draw (v0.4.0 minus v0.3.0) | 34,916 | 30,984 | Once per proof for this layer |
| Line commitment mix and challenge draw (v0.5.0 minus v0.4.0) | 34,944 | 30,998 | Once per proof for this layer |
| Both challenges and one opening | **361,590** | **322,969** | Same 360-byte packet and 363-byte unlock |

The query block calls BLAKE2s **17 times** with one compression per call in this layout. Trace and composition authentication each use one leaf and three branch hashes. Circle FRI uses two leaves and three branches, and line FRI uses two leaves and two branches. The two transcript challenges add four calls per proof. The six query-time leaf hashes, eleven branch hashes, the PCS answer arithmetic, and the FRI folds grow with opened paths when each path is emitted independently. A multiproof can reuse tree nodes, and FRI paths that meet share a folded position. Any such saving requires a measurement on that layout. [Recorded three-block comparison](feasibility-v0.5.0.json) · [Native lifted Merkle verifier](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/vcs_lifted/verifier.rs)

## Missing runtime work

| Frequency | Validation still specialized or outside the fixture |
| --- | --- |
| Once per proof, dependent on the AIR and sample schema | Bind the public inputs and all commitment phases into the live transcript. Draw the composition challenge and OODS point, construct the masks, reconstruct the split composition evaluation, and enforce its equality to the AIR quotient at OODS. The square fixture currently performs the equality and sample specialization at build time. General AIRs also need their preprocessed, interaction, and shifted sample schedules. |
| Once per proof or per declared sample batch | Absorb the native OODS values, draw PCS batching randomness, and form the conjugate-line coefficients and powers. A larger profile can add lifting, periodicity checks, and different sample counts. Mix the terminal polynomial and nonce and enforce the selected degree bound and PoW rule. |
| Per raw draw or distinct opened path | Sample and mask query words at runtime, deduplicate and map the indices across trees and FRI levels, authenticate the resulting native multiproof, and compute the denominator at each queried point for each sample batch. The fixture authenticates runtime rows and folds them using the schedule, quotient constants and twiddles specialized by the builder. Wider profiles also need their native layer layout, including packed leaves when applicable, and terminal polynomial evaluation at the final folded queries. |

For the current neutral AIR transcript, a literal runtime replay of the remaining schedule would process **13 fixed BLAKE2s compression blocks plus `ceil(raw_queries / 8)` for query sampling**. This count covers configuration and offset, three upstream roots, the composition and OODS draws, the three blocks for the ten OODS values plus the live digest, the PCS draw, and mixing the terminal constant and nonce. It assumes a first-block success for each secure draw and omits any PoW verification work for the zero-bit profile. Constant prefixes and unused draws can lower that count. The measured challenge additions give an order-of-magnitude reference for small single-block hashes. The three-block sample hash and runtime OODS and PCS field arithmetic lack a compiled byte measurement. [Native AIR verification order](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/verifier.rs) · [Native PCS verifier](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/verifier.rs) · [Native quotient arithmetic](https://github.com/starkware-libs/stwo/blob/3e233e8fbb4cf2bedd33806960eb6980745f1b32/crates/stwo/src/core/pcs/quotients.rs)

## Budget and decision metric

For an initial byte budget, charge each materialized path at the full measured one-path block cost and allow no saving for common siblings, shared stage constants or glue. Keep this fixture's depth, column widths, fold strategy and existing challenge checks. Under these assumptions the **partial lock** budgets for `q` emitted paths are `69,860 + q × 291,730` bytes archived and `61,982 + q × 260,987` bytes in the trial. The formulas apply to repetition of the measured path shape. A different AIR, degree bound, blowup, PoW profile or grouped multiproof can change the layout and cost, and the unimplemented runtime work is outside both numbers.

| Emitted paths in the budget model | Archived lock budget | Trial lock budget |
| ---: | ---: | ---: |
| 1 | 361,590 B | 322,969 B |
| 2 | 653,320 B | 583,956 B |
| 4 | 1,236,780 B | 1,105,930 B |
| 8 | 2,403,700 B | 2,149,878 B |

Use **remaining byte headroom** as the selection metric. Given an application allocation `B` for lock plus unlock Script bytes, calculate `B − F − q × (P + 363)` using fixed cost `F` and the per-path lock block `P` above. Charging 363 bytes per path gives the model no witness-packing credit. This headroom is the allowance for the remaining AIR/OODS/PCS work and target-specific overhead. At an illustrative **1,000,000 B** allocation, three paths leave **53,861 B** archived or **153,968 B** in the trial. Four paths exceed the allocation in both versions before the remaining stages. Under that budget, a target requiring four or more separately emitted paths needs measured path sharing or a different verification layout before further direct-Script expansion is worth evaluating. Use the selected AIR and distinct opening geometry when measuring that alternative. Both interpreters here executed standalone Script, with node admission and fees unmeasured.

As a further allowance in the same example, assign each pending compression half the larger measured two-compression challenge increment. The literal 14-compression schedule then reserves **244,608 B** archived or **216,986 B** in the trial, enough to consume either three-path remainder before OODS/PCS arithmetic. This is a budget allowance derived from the challenge blocks. Constant-prefix specialization, multiblock hashing and the actual field-arithmetic layout can move the compiled result.

## Controlled trial

The sole change fuses BLAKE2s `G`'s adjacent additions into `((a + b) + message) mod 2³²`. The three inputs are unsigned LE32 words and their integer sum is below `2³⁴`. One decode per input and one final reduction yield the same fixed-width word as two serial modular additions. Hash rounds, inputs, roots, transcript, openings, folds and acceptance constraints stay the same. The full Script saves **38,621 B (10.7%)** and the one-path block saves **30,743 B**. Both offline interpreters accept the archived witness and reject the same changed line opening. The three-max-word boundary vector checks the wrap. The trial is a measurement separate from the existing version candidates. [Measurement code](../reference/measure_feasibility.py) · [Forth fragment](../forth/measure-add-three.fth) · [Recorded results](feasibility-v0.5.0.json)

```sh
PYTHONPATH=src:. python3 projects/stwo-circle-fri/reference/measure_feasibility.py
```

Add `--chain-gang` when the pinned binding is already available to reproduce the independent standalone results.
