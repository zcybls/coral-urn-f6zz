# Titer chart studio

## Problem & Scope

A chart can show a plausible trend even when its source contains only category codes. A second source of error arises when an analyst plots a mean, labels its interval as a standard deviation and reports a sample count that includes unrelated cells. This package uses the same recorded observations for selecting axes, calculating marks and writing captions. A separate pass checks the saved figures and their numerical evidence.

The example data describe synthetic titers, strain labels, batches and optical density. The advisor reads the actual source table and an optional dictionary. It distinguishes identifiers, nominal labels, ordered levels, dates and continuous measurements. The output explains which comparisons each recommended chart supports and why alternatives such as unordered pies or parallel bars for a time series can mislead. A dictionary entry takes priority over a value-based guess.

One figure can contain several related questions. Each panel has its own title, axis labels, sample counts and statistical description. The release counts source rows once even when several panels reuse the same table. Captions are available independently in English and Chinese and keep supplied names and units.

## Engineering Architecture & Explicit Limits

A single entry point handles advice, production and independent review. It reads a delimited file or an ordinary table from an immutable, query-only SQLite snapshot. Pending database changes, ambiguous headers and unusable selected measurements block plotting. Category codes preserve their spelling. Calendar positions retain elapsed spacing even when adjacent labels would overlap. Ordered labels can use a declared sequence.

Bars and dots show arithmetic means. The uncertainty choices are sample SD, SEM, pointwise Student t limits or no bars. Boxes and violins preserve the observations within each group. Histograms share bin edges and include the final maximum. Scatterplots can show an intercept-bearing least-squares fit with a pointwise 95% band for its mean. Stacks use nonnegative component sums. Heatmaps use cell means, a sequential color scale and a numerical ledger. Incomplete matrices and stacks require an explicit data decision.

Significance annotations require an opt-in comparison and at least three observations in every participating group. Shapiro–Wilk and median-centered Levene screens guide the choice of independent-sample method. Two groups use Student t, Welch t or Mann–Whitney. Larger sets use ANOVA with Tukey HSD or Kruskal–Wallis with tie-corrected Dunn comparisons and Holm adjustment. The saved plan retains all pairwise probabilities. Brackets appear only when the overall and individual thresholds are met. A smaller sample carries an explicit descriptive decision.

These procedures assume independent observations. They do not repair confounding, dependence or repeated measurements. A normality screen has limited power in small groups. A confidence band for a fitted mean cannot predict the spread of individual future readings. Displaying a stacked sum requires additive quantities in compatible units. A reviewer must establish those conditions from the scientific design.

The renderer uses journal column widths, 300 DPI raster output, editable SVG text and TrueType PDF embedding. A two-pixel perimeter check detects clipping. The audit measures rendered ink within each panel and compares luminance and simulated deuteranopia. Similar colors can produce warnings where hatches or markers provide additional identification. The validation record separates layout advisories from errors in the plotted evidence. The second attempt can improve spacing and palette separation while preserving the requested physical width.

The numerical verifier checks the SHA-256 of the raw table, reopens the observations, rebuilds counts and checks interval widths using centered sums. It checks the regression band against a separate fitted-line calculation. The review command renders the chosen attempt again and compares all three formats, so a replacement file and a matching edited digest cannot pass on their own. Exact replay requires compatible fonts, scientific libraries and rendering versions. The optional PDF raster inspection needs PyMuPDF.

## Offline Synthetic Verification Results

Run `python3 -B demo/guardrail_probes.py` for six offline synthetic guardrail probes.
All six passed, including checks for a shifted histogram count and an edited vector title with a matching digest.
These results are not official benchmark scores.

These are offline synthetic verification runs, not official benchmark scores. CPython 3.14.3 executed the suite on locally generated data. The demo generated its own input table, reopened the saved figure and repeated the analysis from the standalone program in temporary storage.

| Test module | Passed | Observed outcome |
|---|---:|---|
| `test_auto_view.py` | 5 | Selected a dictionary-backed view, rendered and reviewed exports, accepted explicit overrides and rejected ambiguous or missing data. |
| `test_delivery_values.py` | 7 | Verified typed finalization, preserved unrelated files, rolled back interrupted publication and rejected links, altered evidence and false completion claims. |
| `test_publication.py` | 14 | Checked dictionary precedence, all five test routes, descriptive fallback, new chart families, irregular dates, physical width and altered exports. |
| `test_assay_series.py` | 12 | Verified sample summaries, source order, histogram boundaries, input rejection and immutable SQLite access. |
| `test_gallery_flow.py` | 19 | Confirmed delivery, bilingual counts, source-change detection, palette retry and uncertainty recalculation. Checked required artifacts, named bindings and closed result fields. |
| `test_ink_layers.py` | 6 | Reopened the paired formats and checked text, overlapping points, zero bars and signed origins. |
| `test_cone_check.py` | 10 | Detected missing or transparent ink, duplicate encodings, invalid resolution and insufficient color separation. |
| **Total** | **73** | **Zero failures, errors or skips.** |

The smoke case used ten rows for two panels. The independent review and standalone replay both exited with code 0. A second fixture injected a long title into panel B and the completed figure retained a layout warning. A changed SVG label failed review even after its recorded hash was updated. Altering one pixel in the second column triggered the edge check. A simulated missing PDF renderer retained a completed vector release with a warning.
