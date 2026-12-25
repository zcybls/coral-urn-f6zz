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
The SVG contains one circle per included member, with its key in `data-member`.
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
