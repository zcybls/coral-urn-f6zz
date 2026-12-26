# Measurement and release rules

- The CSV header must contain unique, nonempty names. SQLite accepts a named table in a closed snapshot. Keep the database and input attachments unchanged.
- An observation contributes once to total N. Each group × coordinate mean uses its own n. Sample SD uses n − 1 in the variance denominator. SEM divides that SD by √n. Never infer missing values, independence or uncertainty from a summary column.
- Categories follow their first appearance within each series. Trend coordinates follow numeric order, elapsed time or explicitly ordered levels. Histograms use common left-closed, right-open bins with the final edge included. Choose 1–100 bins or use the default ceiling of √N capped at 50.
- Bar and histogram rectangles start at zero. Signed observations may extend below the axis. A short colored rule marks a true zero without giving it height.
- Read back the 300 DPI PNG using the measured axes bounds. Require at least 12 opaque fill pixels for each series and at least 300 DPI on both axes, allowing PNG resolution rounding.
- Convert each observed Okabe–Ito color to linear sRGB. Compute luminance using weights 0.2126, 0.7152 and 0.0722, then encode as an 8-bit grayscale level. Apply the full-severity Machado deuteranopia matrix and compare the transformed colors in D65 CIELAB.
- Flag grayscale gaps below 16 or simulated ΔE76 below 20. These are screening thresholds. Inspect any remaining warnings against the actual hatching, marker shapes and line styles, especially with six or seven groups.
- Missing marks, duplicate encodings, missing glyphs, overlapping text and clipping require review. A tie between attempts keeps the first render. The audit records both attempts when the second was needed.
- The result exposes `family`, `reason`, `n`, `error_definition`, `style_map`, `svg`, `png`, `caption`, `plotted`, `qa`, `warnings`, `files` and `source_hashes` when available. Use `result_keys` to map requested field names to these facts.

## Export and readback

- Select `ci95` for the two-sided mean interval using a Student t quantile with n − 1 degrees of freedom and sample SD divided by √n. This is a pointwise interval. A second pass reads the original CSV or immutable database and checks counts, centered sums, errors and every raw pair or bin.
- The saved SVG must contain text and paths. The PDF must be complete, retain vector content and contain no raster image layer. With PyMuPDF available, a second renderer reads the text and paths and checks the outer edge of the rendered page. PNG inspection checks the outer two pixel rows and columns independently.
- The English and Chinese captions share the supplied names and units. `sampling.json` records the denominator and uncertainty definition. Additional result keys include `pdf`, `caption_md`, `caption_zh` and `sampling`. The result's `all_present` reflects checked artifacts and requested keys. Review all remaining warnings before publication.

## Significance and fitted trends

- Comparisons are opt-in. Assume independent observations and select the groups before viewing the test results.
  Every group must have at least three members. Shapiro–Wilk examines each nonconstant sample up to 5,000 values.
  Median-centered Levene checks equal variance. An unassessable normality screen routes to ranks.
- For two normal groups use Student t with equal variance or Welch t otherwise. Use two-sided Mann–Whitney for the rank route.
  For larger groups use one-way ANOVA and Tukey HSD when normality and equal variance pass.
  Otherwise use Kruskal–Wallis with pooled, tie-corrected Dunn comparisons and Holm adjustment.
- Brackets require an omnibus or two-group probability at or below the declared alpha.
  Each pair must also meet that threshold. Symbols denote p at most 0.05, 0.01 or 0.001 respectively.
  Keep all pairwise probabilities in the ledger. A nonsignificant result cannot establish equivalence.
- Constant samples retain their measured values. An entirely constant comparison has no estimable variability.
  A constant violin is represented by the median marker. Confirm any small-sample density interpretation separately.
- Scatter regression fits each series with an intercept. The 95% band uses a t critical value with n minus two degrees of freedom,
  residual variance and the leverage of the fitted mean. It is a pointwise mean interval. Prediction of future readings needs additional variance.

## Independent checks

Check the physical dimensions in SVG points, PDF points and PNG pixels. The plot retains editable SVG labels
and embeds TrueType fonts in PDF. Each panel receives a separate data-area inspection. A matrix uses a sequential
palette, per-value fill checks, luminance ordering and a simulated deuteranopia check.
Missing marks, mismatched counts and false significance brackets block publication.
Check clipping, collisions and runtime warnings in the validation record after the spacing retry.
Similar tones are advisory when secondary encodings remain available.

The verifier reopens the original data, reconstructs sample counts, checks errors with centered sums and recomputes
the scatter band from a separate regression calculation. It reads each saved figure and compares the captions,
report, numerical table and replay program. The separate review command renders the selected attempt again.
Exact export comparison requires the same fonts and rendering environment.
