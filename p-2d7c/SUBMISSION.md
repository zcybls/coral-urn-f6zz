# Strain inference

## Problem & Scope

Scientific tables often mix measurements, identifiers and class labels. A strain recorded as 1, 2 or 3 may look like a continuous predictor. Two visits can appear in different row orders, and a duplicated export can make an apparent effect look more precise. This skill separates inspection of the recorded variables from estimation and checks the published conclusions against the source.

The examples use synthetic assay readings. The same field rules apply to ordinary materials, plant or composition tables. An exploratory run inventories every supported table and highlights small sets of integer codes. It makes no confirmatory claim. For a declared design, the analyst supplies the roles, comparison direction and error rate. The output includes numerical evidence, a readable interpretation, an independent check and a program for replaying the case.

The analysis routes cover independent groups, binary outcomes, regression, paired observations and correlations. Data provenance, missing records and the meaning of a subject key determine the sample. The package cannot determine from values alone whether two identical measurements are biological replicates or accidental copies.

## Engineering Architecture & Explicit Limits

The source reader accepts delimited tables and closed SQLite snapshots. It turns on query-only mode and uses an authorizer to restrict SQL to read operations and approved functions. Custom SELECT and WITH queries must provide unambiguous column names. A pending journal or WAL blocks intake. A numeric expression interpreter supports arithmetic, named transformations and ordered bin cut points. Missing values and invalid domains remain visible through the selection audit.

The confirmed group, binary and regression route checks raw fields, role descriptions, group order and identifier consistency. It records missing cells, repeated rows, outliers and mismatches separately. A repeated declared record key blocks inference until identity is resolved. Exact duplicate rows without a conflicting key remain in the primary fit. A separate fit removes later copies, reports both sample counts and identifies an unestimable reduced model when necessary.

Group comparisons report mean and rank analyses together. Pairwise estimates include Holm adjustment, simultaneous intervals and standardized effects. The binary route reports Fisher's exact probability, conditional odds limits and the difference of risks. Regression uses centered QR, HC3 covariance, residual checks, leverage, Cook's distance and RESET-2. Independent recalculation uses rank sums, fixed-margin probabilities and a separate SVD regression implementation for these designs.

Paired analyses map records by subject and measurement label. They show the complete-pair mean difference alongside the marginal counts and means. A signed-rank result concerns ranks. The accompanying t interval estimates the mean change. Pearson and Spearman correlations use complete observations for each declared pair of fields. Fisher z intervals require more than three members and are approximate for rank correlations. Holm adjustment operates within the declared family. The checker regenerates selected rows, estimates, plots and reports and also tests direct identities for paired differences and correlations.

The report records unavailable optional diagnostics without invalidating verified estimates. An explicitly required missing figure remains a blocker. Contract bindings select calculated fields for a fresh release. They cannot supply replacement statistics. An explicit file allowlist sends unlisted evidence to the work directory, where it remains available to the checker. Standalone replay embeds the implementation and resolved plan and needs the original observations and compatible installed libraries.

The methods assume independent observational units across subjects. They do not fit clustered, weighted, longitudinal mixed-effects or survival models. In-memory profiles require tables that fit local resources. Automated checks cannot confirm independence, validate a scientific hypothesis or establish a causal effect.

## Offline Synthetic Verification Results

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes.
All six passed, including checks for a duplicated endpoint, an invented Fisher p-value and a missing Holm correction.
These results are not official benchmark scores.

CPython 3.14.3 ran the tests in temporary directories with local scientific libraries.

| Test module | Passed | Observed outcome |
|---|---:|---|
| `test_analysis_plan.py` | 14 | Checked pairing, Holm families, SQL, derived values, exact-copy refits, open result fields, artifact lists and restricted replay evidence. |
| `test_cohort_tests.py` | 9 | Verified Welch contrasts, rank tests, Holm inversion, Fisher probabilities and boundary cells. |
| `test_column_gate.py` | 13 | Rejected unconfirmed roles and code-as-slope mistakes. Profiling preserved inputs and existing plans, identified malformed tables and blocked SQLite writes while returning a digest and draft. |
| `test_fit_diagnostics.py` | 9 | Compared HC3 results with independent fits, checked influence and rejected singular inputs. |
| `test_raw_audit.py` | 5 | Traced incomplete records, unusual headers and modified interval endpoints back to the source. |
| `test_study_flow.py` | 15 | Verified complete study releases, missing dependencies, figure checks and substituted reports. Exercised artifact presence, unavailable fields and closed contracts. |
| **Total** | **65** | **Zero failures, errors or skips.** |

The paired smoke case contained six initial readings and five follow-ups. The saved plot and test used five subjects. A standalone replay produced identical analysis JSON and the demo exited with code 0. Fault injection changed a reported p-value, interval width, denominator and plotted key. Recalculation rejected each edit.

An independent synthetic SQLite check used a descending source order and two missing follow-ups in 18 rows. The paired estimate used 16 subjects. Changing the same probability in both saved analysis copies still failed verification. A separate exploratory run found both database tables and flagged the integer class codes for review.
