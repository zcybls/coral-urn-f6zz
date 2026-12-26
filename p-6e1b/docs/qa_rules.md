# Analysis and verification rules

## Exact-decimal workflow intake

- Keep IDs as recorded. Text `001` and `1` identify different records. Missing or invalid IDs receive source-specific row labels. Row numbering starts at one after the header.
- Mirror reconciliation compares exact group labels and decimal values. A matching pair contributes one observation. Pending SQLite journals, views and ambiguous column mappings block analysis.
- A measurement may have up to 24 significant digits and a nonzero magnitude from 10⁻¹² up to but excluding 10¹³. Retain signed readings and true zeros. Resolve numeric missing-value codes before analysis or identify them through QC. Numeric sentinels cannot be distinguished from genuine readings without context.
- Each intake exclusion identifies the affected rows and reasons. The `excluded_entries` count covers intake only. Records with `scope` set to `sensitivity` also appear in the accepted cohort.

## Estimation

- Primary rows include all accepted IDs. For n ≥ 4, interpolate Q1 and Q3 at zero-based positions (n − 1)p. Drop values strictly outside Q1 − 1.5 IQR and Q3 + 1.5 IQR from sensitivity rows only. Equal quartiles give a zero-width interval. Smaller groups retain all values.
- Report N, arithmetic mean, median and sample SD. Use half-even rounding after estimation. The sample SD for n = 1 is null in JSON, empty in CSV and an em dash in the figure and report.
- The main calculation uses high-precision decimal sums and sums of squares. A separate implementation uses exact fractions, centered deviations and integer comparison with rounding midpoints. It reads the sources again, recomputes flags and compares persisted estimates with no tolerance for drift.

## Publication

- All estimates use fixed decimal strings. Review the visible positions, raster ink, text extents and glyph coverage. The print export uses 320 DPI. A single figure is limited to 48 megapixels and 9,000 pixels in width. If a figure is required, an oversized plate or unavailable font prevents completion.
- A failed independent comparison prevents release of the inconsistent artifacts. A missing optional renderer preserves verified tables and ledgers with a warning. A later pixel audit needs the original fonts and rendering environment.
- Map contract fields with `result_keys`. Supported facts include `intake`, `measure`, `unit`, `places`, `n`, `counts`, `statistics`, `sensitivity_omissions`, `ledger`, `exclusions`, `table`, `figure`, `vector`, `report`, `visual_check`, `numeric_check`, `files` and `source_hashes`.

## Five-stage replay

1. Capture the raw file inventory and a canonical hash of all case and plan fields.
2. Record the reconciled ID set, rejected records and counts from each source.
3. Freeze the primary and sensitivity summaries and the sensitivity-only omissions.
4. Preserve the hashes of the rendered comparison, table, report and visual findings that exist.
5. Store the result of the independent rational-arithmetic comparison.

Each JSON checkpoint is created exclusively and contains a digest of the previous file and its own payload. The verifier reopens the original sources, recomputes estimates and checks every link. A changed checkpoint is a failure. These checks detect drift within a release. They provide no third-party authentication. The result exposes `checkpoints`, `replay_sha256` and a measured `all_present` when allowed by the contract.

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
- Binary comparisons use two groups and a declared event. If an expected count is below five, an intended
  Pearson chi-square test falls back to Fisher's exact test and records a warning.
- An unavailable optional renderer cannot invalidate verified numbers. Check requested figures against the
  actual contract. A failed required artifact remains an unresolved requirement.
