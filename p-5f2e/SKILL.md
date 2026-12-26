---
name: titer-chart-studio
description: Recommend and render publication charts from CSV, TSV or SQLite, verify sample counts and uncertainty, and export editable SVG, vector PDF, print PNG and bilingual captions.
---

# Plot research measurements

Read `/input/task.md`, `/input/case.json` and the data dictionary.
Confirm what each observation represents, which units apply and whether rows are independent.
Keep the source read-only. Use separate input, work and release directories.

Follow the full inspect -> plan -> build -> verify -> finalize workflow for each case.

## Inspect the data

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/plot_assays.py" --advise
```

Read `/app/work/advisor.json`. The advisor profiles observed values and explains rejected alternatives.
Supply `--dictionary attachments/dictionary.json` for a separate dictionary.
An explicit role overrides heuristics. Review low-cardinality numeric codes before treating them as measurements.
For SQLite choose a named `table` in a closed snapshot with no pending writes.

## Choose a chart

- Compare group means with `bar` or `dot`. Use `box` or `violin` to show within-group distributions.
- Show a single measurement with `histogram`. Omit `x` and choose a common `bins` count.
- Use `scatter` for measured pairs. Add `regression` set to `ols` for a fitted line and a 95% mean band.
- Use `line` for numeric, ISO datetime or explicitly ordered positions.
- Use `stacked_bar` for additive components. The component field is `group` and segment heights are sums.
- Use `heatmap` for cell means. Supply `x`, `y` and `value` for column, row and measurement.
- A single `chart` or a list of `panels` shares one source table. Each panel has its own axes and denominator.
- Rotate crowded category labels. More than seven independent series can be split into lettered panels.
- Choose `single` for 3.3–3.5 inches or `double` for 7 inches. Keep units in axis labels.

## Minimal plan

Keep the case ID and contract in the input case. Save the supplemental plan as `/app/work/view.json`.
The example assumes independent rows and two or more strains. Use the source's exact headers.

```json
{
  "source": "attachments/titers.csv",
  "column": "single",
  "chart": {
    "goal": "compare",
    "family": "dot",
    "x": "strain",
    "y": "titer",
    "error": "ci95",
    "significance": true,
    "alpha": 0.05,
    "title": "Titer across strains",
    "x_label": "Strain",
    "y_label": "Final titer (g/L)"
  }
}
```

Only enable `significance` for independent comparisons. Review the Shapiro–Wilk and Levene screens.
Read the selected test, adjusted comparisons and thresholds in `plotted.json` and both captions.
Keep descriptive results when a group has fewer than three observations.
Specify `none`, `sd`, `sem` or `ci95` for the error definition. Never estimate a singleton variance.

## Build and verify the figure

Reuse `/app/output` for revisions. The runner atomically replaces regular files and rejects links
and parent traversal. Keep the work directory separate. Omit `--plan` for a self-contained case.
The second command checks saved outputs against the same input and settings.

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/plot_assays.py" --plan view.json
python3 -B "$SKILL_ROOT/scripts/plot_assays.py" --review --plan view.json
```

When `allowed_files` is absent or empty, check that `/app/output` contains `figure.svg`,
`figure.pdf`, the 300-DPI `figure.png` and `caption.md` together. A nonempty allowlist can divert
supporting files to `/app/work/evidence`. Keep them available for review.
Compare `caption.md`, `caption.txt` and `caption_zh.txt` with `sampling.json` and `plotted.csv`.
Review recomputes the raw table's SHA-256 and compares it with `raw_data_sha256` in `inspection.json`.
Inspect each panel at print size. Check bracket placement, error bars, signs and true zeros.
Review `inspection.json` for two-pixel edge ink, luminance separation and PDF inspection mode.
Read `report.md` and `result.json`. Keep `reproduce.py` with the original data and environment details.

## Finalize the receipt

Read `/app/output/result.json`. Check `case_id`, `status`, input paths and SHA-256 hashes in `sources`,
`uncertainty` and `change_record`. Open releases also include `fields`, `report` and `artifacts`.
Contracts can use JSON Schema `required` and `properties`, per-key objects with `type`, `required`
and `value`, or `required_fields`, `required_files` and `allowed_files`.

Inspect `output_contract_check.needs_agent_mapping` even if the charts look complete.
For missing fields, write a JSON object with the exact requested keys and evidence-backed values
to `/app/work/contract_values.json`. Preserve numbers, booleans, strings, lists and objects.
Apply the values and verify the release again.

```sh
python3 -B "$SKILL_ROOT/scripts/plot_assays.py" --finalize-values /app/work/contract_values.json
python3 -B "$SKILL_ROOT/scripts/plot_assays.py" --review --plan view.json
```

Reopen the receipt. Require `contract_valid` to be true, `needs_agent_mapping` to be empty and
`status` to be `completed`. Correct any data or rendering failure and repeat the build and checks.
A field mapping cannot repair invalid evidence.

## Failure and fallback

| Finding | Response |
|---|---|
| Missing or censored selected value | Resolve the source meaning before plotting. |
| Ambiguous order or incomplete stack | Declare levels or supply the missing component explicitly. |
| Any group has n below three | Use descriptive marks and disclose that no test ran. |
| Optional PDF raster check unavailable | Retain the vector checks and read the warning. |
| Similar colors after retry | Inspect redundant hatches and markers in grayscale. |
| Any panel fails or a saved value differs | Withhold the figure and correct the affected panel. |

See [QA rules](docs/qa_rules.md) and [contracts and examples](docs/contract_and_fallbacks.md).

## Pace a 64-request / 900-second run

Allow 10 requests and 120 seconds for intake, 14 and 180 for the chart plan,
24 and 360 for rendering and inspection, and 16 and 240 for readback, replay and delivery.
