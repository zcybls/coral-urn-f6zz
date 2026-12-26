# Batch analysis desk

## Problem & Scope

A batch log and a review database can describe the same observation. Appending both copies would inflate the sample, while joining repeated IDs can multiply it again. A separate error occurs when a paired test loses a subject to a missing follow-up but the plot still shows that subject. This package records which source rows survived each decision and binds each estimate to its own included members.

The supplied examples use synthetic fermentation measurements. A typical question asks how much the recorded titer changed between two visits. The paired estimate uses only subjects observed at both visits. A separate table reports the means at each visit using all available readings. The difference of those marginal means can answer a different question when one visit is missing. The report names the direction of subtraction and keeps those quantities separate.

The package retains the original group-summary route for fixed-precision descriptive work. An explicit analyses list selects the multistep route. Both produce reviewable local evidence. Neither route chooses a test by looking for the smallest observed probability.

## Engineering Architecture & Explicit Limits

The runner separates input, working and release directories. It reads the case and supplemental settings before calculating estimates. A plan can complete missing information. Conflicting case fields stop the run. Input inventories bracket execution so an edit during analysis cannot pass as an unchanged source.

The delimited reader accepts CSV and TSV with UTF-8, UTF-16 and GB18030 decoding. SQLite opens a frozen read-only snapshot with query-only mode, an authorizer and a restricted set of built-in functions. A nonempty journal or WAL requires a closed copy. Named SELECT and WITH results can provide mirror measurements, summary metrics or dimension tables. Reconciliation keeps one agreeing observation per ID. Joins require declared cardinality and reject ambiguous overlapping columns. A numeric expression interpreter limits derivations to known fields, arithmetic, selected functions and explicit bin boundaries. Invalid domains yield an unavailable value.

The original descriptive workflow reconciles exact decimal readings and saves five linked checkpoints. Its separate audit derives means, quartiles and rounded sample deviations using rational arithmetic. The multistep workflow records the observations, SQL results, flow, excluded keys, plot points and estimates. It supports independent and paired comparisons, correlations, two-by-two tables and ordinary least squares. Omnibus comparisons retain the entire Holm-adjusted pairwise family. A sparse chi-square table uses Fisher's exact test with a warning. Regression includes HC3 uncertainty, residual diagnostics, leverage, Cook's distance and a squared-fitted-value RESET check.

Primary estimates retain extreme observations. The second estimate applies the stated quartile fence or removes observations with Cook's distance above 4/n. A failed secondary fit carries its reason. The primary model remains visible. The SVG embeds member IDs for every mark. The verifier rereads raw tables, rebuilds both estimates and compares the saved Markdown, intervals, denominators, ledgers and visible points. It also checks selected results with separate statistical identities. Regeneration shares the source parser and model routines, so it cannot detect every systematic modeling error.

Data reside in memory. A supplied SQL statement still needs scientific review of its grouping and join semantics. The binary route is limited to two groups and two outcomes. Rank tests concern distributions, and Fisher z intervals for Spearman correlations are approximate. The standalone replay includes the implementation and settings. It requires the original inputs and compatible local libraries. Only an explicit file allowlist diverts auxiliary evidence to the work directory.

## Offline Synthetic Verification Results

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes.
All six passed, including checks for a disguised SQLite write and a change to both copies of a saved estimate.
These results are not official benchmark scores.

These are offline synthetic verification runs, not official benchmark scores. The suite ran under CPython 3.14.3. The demo used temporary files and replayed the saved analysis in a second directory. No external database, model or service participated.

| Test module | Passed | Observed outcome |
|---|---:|---|
| `test_delivery_values.py` | 7 | Verified typed finalization, preserved unrelated files, rolled back interrupted publication and rejected links, altered evidence and false completion claims. |
| `test_analysis_plan.py` | 21 | Rebuilt paired membership, checked SQL and joins, exercised all inference families and rejected edited estimates and marks. |
| `test_desk_flow.py` | 19 | Replayed source checkpoints, caught changed evidence and retained an exclusion ledger for an empty cohort. Checked missing artifacts, aliases and closed result fields. |
| `test_run_register.py` | 8 | Reconciled leading-zero IDs once and excluded conflicting, repeated and one-sided records. |
| `test_strain_estimates.py` | 9 | Checked quartile boundaries, exact rounding, singleton SD and extreme offsets. |
| `test_estimate_plate.py` | 7 | Detected altered pixels, DPI, labels and marker locations. |
| **Total** | **71** | **Zero failures, errors or skips.** |

Fault injection changed a denominator, p-value, mean difference and confidence half-width without relying on a hash mismatch. The raw check rejected each change. A separate mutation substituted a missing subject in the SVG. The verifier rejected the altered mark. The optional-renderer test completed with a warning, while a contract requiring the missing plate stayed partial.

The smoke run supplied six synthetic records with one missing second visit. Five complete pairs entered inference. All six initial values contributed to the marginal summary. The saved analysis and the standalone replay agreed byte for byte, and the demo exited with code 0.
