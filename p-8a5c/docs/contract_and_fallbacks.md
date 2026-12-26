# Chart plans and delivery contracts

## Sources and decisions

Use `source` for a relative CSV, TSV or SQLite path. Automatic selection can identify one ordinary SQLite table. Name it explicitly when several exist.
Delimited files accept UTF-8 with an optional BOM and BOM-marked UTF-16.
Set `dictionary` or `data_dictionary` to an inline mapping or a local JSON, CSV or TSV file.
Automatic discovery looks for `data_dictionary.json`, `dictionary.json` or their CSV equivalents at the input root or under `attachments/`.
A dictionary can wrap its entries in `columns`. A table dictionary uses `column,type` with an optional pipe-separated `order`.

```json
{
  "dictionary": {
    "run": "identifier",
    "strain": "nominal",
    "phase": {"type": "ordinal", "order": ["Early", "Middle", "Late"]},
    "sample_date": "datetime",
    "titer": "continuous"
  }
}
```

The advisor reads real values and lists field types, missing counts, distinct values and examples.
Dictionary roles take precedence. An identifier carries identity and no implied distance.
Dates use ISO spelling. For a nonnumeric ordinal axis, provide the order in the chart or dictionary.
A recommendation still needs a scientific decision about aggregation and independence.

## One table, several panels

```json
{
  "source": "attachments/titers.csv",
  "column": "double",
  "panels": [
    {"goal": "compare", "family": "box", "x": "strain", "y": "titer",
     "title": "Titer distribution", "significance": true, "alpha": 0.05},
    {"goal": "relationship", "family": "scatter", "x": "density", "y": "titer",
     "title": "Observed association", "regression": "ols"},
    {"goal": "composition", "family": "stacked_bar", "x": "strain", "y": "amount",
     "group": "component", "title": "Component totals"},
    {"goal": "matrix", "family": "heatmap", "x": "strain", "y": "batch",
     "value": "titer", "title": "Mean titer"}
  ]
}
```

A chart can declare `width_inches` in the single-column interval or exactly 7.0 for a double column.
The default is 3.4 inches for one panel and 7.0 for multiple panels. A retry retains the specified width.
The chart title and axis labels are literal text. Supply measurement units in the labels.
Observed categories keep their first-seen order unless an explicit `order` is supplied.
Component sums must be nonnegative. State a real zero explicitly in a matrix or stack.
A missing combination is never converted into a measured zero.

Use `group` for separate series. With multiple series and significance enabled, the comparison family consists of all observed series-by-category cells.
Do not enable that test for paired, hierarchical or repeated observations. For more than seven independent series, rendering can create additional lettered panels.
Stacks and significance families must remain together. Split their scientific question explicitly if it exceeds the supported display size.

## Output mapping

The full release contains `figure.svg`, `figure.pdf`, a 300-DPI `figure.png`, `caption.md`, `caption.txt`, `caption_zh.txt`, `plotted.csv`, `plotted.json`,
`sampling.json`, `inspection.json`, `report.md`, `reproduce.py` and `result.json`.
The receipt uses `n` for the number of source rows. `panels` carries per-panel counts and comparisons.
For a single comparison, `test` and `significance` are also available at the top level.
Map custom keys with `result_keys`. A closed JSON object does not restrict artifact delivery.

```json
{
  "case_id": "batch-summary",
  "output_contract": {
    "required": ["sample_count", "svg"],
    "required_files": ["figure.svg", "result.json"],
    "allowed_files": ["figure.svg", "result.json"]
  },
  "result_keys": {"sample_count": "n"}
}
```

Only an explicit filename allowlist restricts delivery. Use flat names and include the receipt.
Other artifacts go to `<bench>/evidence/`. Keep this folder for `--review` and use a fresh work directory per case.
An omitted, empty or null allowlist and a wildcard allow the full bundle.
The standalone replay needs the original input and compatible fonts and libraries.
Pass `--bench` to replay if restricted auxiliary files need to persist.

## Interpretation and recovery

A missing optional PDF renderer leaves a structural check, an intact vector PDF and a warning.
Missing Matplotlib or Pillow prevents a verified publication plate. The runner retains available numeric evidence.
If the sample is too small, a requested test is recorded as `not run`. If a cell is a singleton on that route,
the panel omits error bars and records why. Missing inputs, invalid chart specifications and changed evidence block publication.
Layout and border warnings remain available in the validation record. Fix the cause and rebuild into the same destination. Review verifies the original table's SHA-256 against `inspection.json`.


Reruns replace verified files atomically. Open runs preserve unrelated files. If a stricter file list
excludes existing unrelated files, recover them under the work directory at the path recorded in
`output_contract_check.previous_output_directory`.
