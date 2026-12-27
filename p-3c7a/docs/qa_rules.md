# Auditing and statistical interpretation

## Raw records

Use a supported delimited file, a named table or a read-only query over a frozen SQLite snapshot. SQL access uses `mode=ro&immutable=1` and `PRAGMA query_only=ON`. Examples and counts precede model selection.

Each successful study preserves source values in `raw_snapshot.csv` and the primary view in `cleaned.csv`.
The four columns of `row_quality.csv` separate missing, invalid numeric, duplicate and outlier evidence.
Tukey flags use inclusive quartiles and a fence of 1.5 times the IQR. Modified Z uses
0.67449 times the deviation from the median divided by the median absolute deviation (MAD).
A magnitude above 3.5 is flagged when MAD is positive. Neither screen changes membership.
Compare `descriptives.csv` with the included members and `posthoc.csv` with the prespecified contrasts.
The assumption checks live in `assumptions.json`. Follow each result to `analysis_evidence.json` and its file hashes.

For confirmed single designs, these additional ledgers record the semantic review.
- `missing.json` records row, column, raw spelling and whether a field participates in the design.
- `duplicates.json` identifies repeated raw rows. Equal replicate readings alone are insufficient grounds for deletion. A declared top-level `record_key` must be unique and complete.
- `outliers.json` screens confirmed quantitative fields by group with inclusive quartiles and strict 1.5 IQR fences for n ≥ 4. It never changes the analysis sample.
- `mismatches.json` records invalid cells, absent variables and differences between declared and observed levels.

## Confirmed single designs

- Review Shapiro–Wilk within nonconstant groups of 3–5,000 and median-centered Brown–Forsythe across groups. A flagged or unassessable screen puts rank results first. Both declared analyses remain in the report. No method is selected by its inferential p-value.
- Two groups receive Welch t and two-sided Mann–Whitney U with tie and continuity corrections. Larger families receive one-way ANOVA and tie-corrected Kruskal–Wallis. Each group needs at least two observations. Student t intervals accompany nonconstant means. Constant groups have explicit variance flags.
- η² is the between-group fraction of total variation. Its interval inverts the fixed-effects noncentral F distribution. Hedges’ g uses pooled SD and the exact gamma correction. Its approximate pointwise interval uses the normal critical value and variance estimate 1/n₁ + 1/n₂ + g²/[2(n₁ + n₂ − 2)]. Interpret those intervals with their distributional assumptions.
- All pairwise differences use the first mean minus the second. Holm tests cover the full family. The `holm_ci` inversion fixes other nulls at zero. Use the separate Bonferroni–Welch `ci` for simultaneous coverage.
- For a binary endpoint, report two-sided Fisher exact p, sample odds ratio, exact conditional odds limits and risk difference with Newcombe score limits. Unbounded or undefined ratios carry explicit flags. Never add pseudo-counts.
- Regression uses centered QR, an intercept, HC3 covariance and residual degrees of freedom. Review residual normality, studentized Breusch–Pagan, leverage above 2p/N, Cook’s D above 4/N and RESET-2 with fitted values squared. The parameter count p includes the intercept. Singular or exact fits leave a descriptive release.

## Recalculation

The separate verifier rereads original columns and checks every audit ledger, the declared design and the report. It reconstructs group estimates, rank sums and contrast limits, enumerates fixed-margin Fisher probabilities or refits regression by SVD with an explicit covariance sandwich and augmented model. Recalculation tolerances are relative 2 × 10⁻⁷ and absolute 2 × 10⁻¹⁰ for group and binary results, or relative 10⁻⁷ and absolute 10⁻⁹ for regression.
The main result supports `gate`, `missing`, `duplicates`, `outliers`, `mismatches`, `descriptive`, `confirmed`, `n`, `mode`, `plan`, `analysis`, `findings`, `verification`, `report`, `visual`, `diagnostics`, `files` and `source_hashes` as available. Bind aliases through `result_keys`.

## Member-level verification

For each analysis, inspect the primary keys and exclusions before interpreting a result.
Every included member has one `data-member` mark. Distribution, pair, correlation and residual plots
use points. Proportion charts and unavailable panels retain member anchors.
The verifier reconstructs rows and estimates, compares the report and rebuilds the SVG from those rows.
A hash match alone cannot approve a changed interval, probability, denominator or member list.

- In long paired data, sort by subject and map condition labels exactly. Never zip unrelated row vectors.
  Report second minus first. The paired t interval estimates the mean difference even when the test uses ranks.
  The Wilcoxon calculation excludes zero differences from the signed ranks. All-zero differences give p = 1.
- Pearson and Spearman use complete cases per pair of fields. Fisher z limits require more than three
  observations. The rank-correlation interval is approximate. Holm adjustment covers each stated family.
- A primary model retains outliers. The sensitivity refit screens the outcome within group, paired differences,
  or both correlation variables with inclusive quartiles and strict 1.5 IQR fences. OLS uses Cook's D above 4/n.
- For omnibus tests, every unordered pair receives a two-sided contrast and a Holm-adjusted probability.
  The contrast methods are Student t for ANOVA, Welch t for Welch ANOVA and Mann–Whitney for Kruskal–Wallis.
- An explicit Pearson chi-square uses the uncorrected statistic for any r × c table, with
  (r − 1)(c − 1) degrees of freedom. Check every expected count and Cramér's V.
  Automatic selection uses Fisher's exact test for sparse 2 × 2 tables. Larger tables retain Pearson
  with a likelihood-ratio sensitivity and a warning for small expected counts.
- For independent groups, automatic selection checks normality and variance before the substantive test.
  Rank comparisons report the Hodges-Lehmann shift with approximate rank-sum limits and rank-biserial r.
  Multi-question contrast intervals are pointwise. Holm adjustment applies to p-values.
- Compare OLS and HC3 uncertainty term by term. Cook's D sensitivity uses a separate refit.
  Every exploratory test belongs to one disclosed Holm family across the screened tables.
- An unavailable optional renderer cannot invalidate verified numbers. Check requested figures against the
  actual contract. A failed required artifact remains an unresolved requirement.

## Unit and membership checks

Use a column's dictionary entry to set `"units":{"dose":"mg/kg"}`, a question's `"unit":"mg/kg"` or
`"column_roles":{"dose":{"role":"numeric","unit_column":"dose_scale"}}`. The last form also accepts
a fixed `unit`. Without a fixed declaration the reader can use an unambiguous parenthesized header unit.
Declare single-letter header units explicitly. Measurement suffixes, a named `unit_column` and
`<column>_unit` companions still participate in conflict checks. An unbound `unit` or `units` column
must contain only recognizable units in its nonmissing cells. Sampling IDs such as U1 and U2 and fields
declared as `identifier` or `categorical_coded` are excluded from this inference. Declare unfamiliar
symbols explicitly. Without evidence the report says `unit unspecified`.

Comparison accepts equivalent powers (`m³`, `m^3`, `m3`), spaces, the micro glyphs µ and μ and common
spellings such as `days` and `d`. No values are rescaled. Prefixes and case remain significant.
A mixture of mg/m3 and ug/m3 blocks that endpoint. Confirm the conversion with the data dictionary
and provide a harmonized source before interpreting it. The raw ledger retains source spellings.
A mixed column has counts but no pooled mean, outlier calculation or descriptive plot.
The missing set includes `?`, `#N/A`, `missing` and `none`. Zero remains a measurement.
The confirmed design gate continues to require bare numeric cells.

Question filters operate on source or derived cells after QC and before complete-case or pair matching.
An equality mapping such as `{"age":28,"batch":["A","B"]}` combines age equality and batch membership.
A list such as `[{"column":"age","op":">=","value":28}]` combines its conditions with AND. Ordered
comparisons are numeric. Quoted labels preserve leading zeros. Missing cells fail the predicate.
Review `filter_excluded_count`, then `excluded_count` for later membership exclusions. The checker
replays the predicates and compares the exclusion ledger, source keys, plotted members and estimates.

If an individual question lacks sufficient variation, group sizes or an estimable model, inspect its
`status`, `reason`, `n` and available group summaries. Only estimable tests enter Holm families.
A completed delivery can include unavailable questions. A plan with none estimable fails.
A duplicate subject-condition key, an unknown field or an incompatible method requires a corrected plan.

## Figures and decisions

Each question records `chart_type` and `chart_rationale`. Distribution plots show the IQR, median and
a mean with a 95% t interval when available. A paired identity line represents no change. The least
squares line on a rank-correlation plot describes the raw scale. OLS panels show residuals against fits
and Cook's D with a 4/n reference. Stacked bars show within-group shares and observed counts.

Use `title`, `study_context`, `question_text`, `narrative` and `conclusions` for supported context.
Set `practical_threshold` on the scale of the reported estimate. The report compares the signed estimate
and interval against that value. A question-level threshold overrides the study value. Review scale and
direction separately for means, slopes, correlations and standardized effects. Non-significance cannot
establish equivalence. Longitudinal models, survival analysis, multiple imputation, mediation, equivalence
testing and causal identification require separate methods.

## Method aliases

| Canonical method | Accepted aliases |
|---|---|
| welch_t | t_test, ttest, ttest_ind, welch, welch_t_test |
| student_t | student_t_test, pooled_t |
| mann_whitney | mann_whitney_u, mwu, rank_sum |
| anova | oneway_anova, one_way_anova, f_test |
| kruskal | kruskal_wallis, kw |
| paired_t | paired_t_test, ttest_rel |
| wilcoxon | wilcoxon_signed_rank, signed_rank |
| pearson / spearman | pearson_r, pearsonr / spearman_r, spearmanr |
| chi_square / fisher | chi2, chisq, chi_squared / fisher_exact |
| ols / describe | linear_regression, lm, hc3 / summary, descriptives |
