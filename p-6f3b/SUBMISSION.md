# Strain inference

## Problem & Scope

Strain codes can look like continuous predictors. A repeated export can overstate precision, and visit rows can arrive in a different order at follow-up. This skill traces study estimates to recorded observations and identifies those ambiguities before interpretation.

The examples use synthetic assay readings. The same field rules apply to materials and composition tables. Without a design the runner profiles supported tables and screens group differences and numeric correlations. One Holm family covers these exploratory tests. A declared study records unit identity, variable roles, comparison direction and error rate. Table values alone cannot establish independence or distinguish a legitimate replicate from an accidental copy.

## Engineering Architecture & Explicit Limits

The reader accepts delimited tables and immutable SQLite snapshots. Query-only mode and an authorizer allow SELECT, WITH and five schema PRAGMAs. Pending journal changes, writes and unapproved functions are rejected. Derived columns use a restricted numeric expression interpreter. An invalid measurement stays blank and is audited separately from missing input.

Each successful study produces a raw snapshot, cleaned view, row quality ledger, descriptives and post-hoc contrasts. The row audit separates missing values, invalid numbers, duplicate groups and outlier flags. Tukey fences and modified Z scores leave primary members intact. Exact copies remain unless a declared policy documents why later copies should be removed. A repeated declared unique key requires identity review.

A plan combines descriptive summaries and 13 inferential methods. Automatic selection uses the design and assumption diagnostics before testing the question. Group analyses report raw-unit contrasts, compatible standardized effects and Holm probabilities. The rank shift interval uses approximate rank-sum inversion. Paired analyses match subject and condition, then report complete-pair estimates and marginal means. Fisher z limits need more than three observations and are approximate for Spearman correlations.

Pearson contingency analysis checks expected counts and Cramér's V in general tables. Fisher inference requires two rows and two columns and includes conditional odds limits and Newcombe risk differences. Regression reports OLS and HC3 intervals, adjusted R², residual diagnostics, Cook's distance and RESET-2. The checker rebuilds observations, independently checks numerical identities and reproduces report and plot evidence. Optional plotting failures appear in warnings. Required deliverables remain subject to contract validation.

The runner stages reruns for the same case, verifies the new evidence and rolls back file replacement errors. A nonempty file allowlist sends unlisted files to the work evidence directory. Open contracts keep the full inventory. A standalone value pass checks canonical evidence and source hashes before updating the receipt. Custom fields cannot replace a computed estimate. Replay requires the original input and compatible libraries.

The methods assume independent units across subjects. Mixed and survival models, multiple imputation, equivalence testing, mediation and causal identification require separate analyses. In-memory tables must fit local resources.

## Receipt, units and delivery

The plan accepts per-question `where` predicates and standard method aliases. A declared primary
question binds the receipt and figure. Context and practical thresholds appear alongside the
recorded estimates and intervals. Each question explains its diagnostic figure. Distribution and
scatter plots retain member-level marks, categorical figures show cell counts and percentages,
and OLS separates residual structure from Cook's influence.

Physical units come from the plan, headers, companion fields or measurement suffixes.
Incompatible scales block pooling. An unavailable question retains its reason and counts.
A multi-question run verifies the remaining estimates, while a wholly unestimable plan fails.
Missing columns and invalid roles still require correction.

The compact receipt keeps estimates and points to full evidence for model vectors. Common
required filenames resolve from standard artifacts or explicit `file_bindings`. A missing custom
file leaves a partial receipt. Standalone finalization verifies the original draft and records the
SHA-256 of each newly supplied, contract-required file. Later changes fail verification.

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
| `test_evidence.py` | 7 | Checked ledgers, duplicate policies, exploratory Holm families, SQL views, figure hashes and unavailable plotting. |
| `test_finalization.py` | 11 | Verified reruns, rollback, mixed value types, standalone finalization, checker CLI flags, immutable facts and open or restricted contracts. |
| `test_fit_diagnostics.py` | 9 | Compared HC3 results with independent fits, checked influence and rejected singular inputs. |
| `test_methods.py` | 6 | Exercised all methods, automatic selection, general contingency tables, rank shifts, OLS and mixed-plan replay. |
| `test_plan_intake.py` | 7 | Ran the documented plan, verified schema reads, blocked writes and detected changed ledgers, estimates and effects. |
| `test_raw_audit.py` | 5 | Traced incomplete records, unusual headers and modified interval endpoints back to the source. |
| `test_study_flow.py` | 15 | Verified complete study releases, missing dependencies, figure checks and substituted reports. Exercised artifact presence, unavailable fields and closed contracts. |
| `test_v2_hardening.py` | 14 | Checked receipt size, CLI output, units and missing values, file binding and adoption, unavailable questions, chart membership, filtering, aliases and primary selection. |
| **Total** | **110** | **96 existing checks and 14 new checks.** |

The generated 1,030-row model used eight predictors and a fixed local random seed. The default
`result.json` measured 24,481 bytes. The complete `analyses.json` measured 303,247 bytes.
The profile printed 594 bytes on the local test paths and the plan printed ten lines. The verifier
accepted the original files and rejected separate edits to the headline and coefficient probabilities.
Receipt size depends on identifiers, the number of questions and any requested aliases.

The paired smoke case contained six initial readings and five follow-ups. The saved plot and test used five subjects. A standalone replay produced identical analysis JSON and the demo exited with code 0. Fault injection changed a reported p-value, interval width, denominator and plotted key. Recalculation rejected each edit.

The documented four-question example produced a three-group Welch analysis, a Spearman correlation, a three-by-two Pearson table and an OLS model. Separate checks rejected edited effects, adjusted probabilities, ledgers and report content. The exploratory screen flagged integer class codes for review.
