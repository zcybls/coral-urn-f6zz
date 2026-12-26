---
name: batch-analysis-desk
description: Reconcile recorded assay observations in CSV, TSV or SQLite, derive variables, run prespecified statistical comparisons and verify plots and estimates against raw members.
---

# Analyze recorded batch measurements

## 1. Inspect the inputs

Start with `/input/task.md` and `/input/case.json`. Read the dictionary and any output contract.
Confirm the observational unit, time order, units, QC rule and research question before choosing a test.
Retain the original data. Put supplemental settings in `/app/work/analysis.json`.

## 2. Plan the sources and analysis

- Use `source` for one table, with an optional SQLite `table` or read-only `sql`.
- Use `csv`, `database` and `sql_queries` for named sources. Declare one `base`.
- For mirrored measurements, use `reconcile` and compare values before counting each ID once.
- Use `joins` for distinct columns. Specify `right`, `on` and `validate` or `cardinality` on every join.
  Declare `1:1`, `1:m` or `m:1`. The runner checks the unique side before joining and refuses `m:m`.
- Preserve leading zeros in keys. Supply a unique `member_key` for repeated long-format observations.
- Set `column_roles` from the dictionary. An undeclared measurement with two to six integer levels
  triggers a warning. Explicit categorical fields and identifiers cannot serve as continuous measures.
- Define transformations with `derive`. Keep bin boundaries and their labels in the plan.
- With `columns` and no `analyses`, the original exact-decimal summary workflow remains available.
- Use `analyses` for per-question complete cases, inference, sensitivity estimates and observation plots.

### Minimal plan

The example compares recorded values from two visits. One row represents one batch.
Paste this object into the work directory. Use the actual names from the data dictionary.

```json
{
  "source": "attachments/titers.csv",
  "record_key": "run",
  "column_roles": {"run": "identifier", "before": "continuous", "after": "continuous"},
  "question": "How did the recorded titer change between visits?",
  "report_template": "Complete pairs {{paired_change.n}}. Mean change {{paired_change.mean_difference}}.",
  "derive": {"change": "after - before"},
  "analyses": [
    {
      "analysis_id": "paired_change",
      "type": "paired_compare",
      "method": "paired_t",
      "subject": "run",
      "before": "before",
      "after": "after"
    },
    {"analysis_id": "spread", "method": "describe", "outcome": "change"}
  ]
}
```

For an external Markdown template, use `report_template_file` relative to `/input`.
Bind `{{metric_key}}` to a calculated scalar with `"metric_bindings": {"metric_key": "paired_change.primary.n"}`.
Unresolved placeholders block release. The verifier rebuilds the text from the raw measurements.

### Select methods before looking at outcomes

- `group_compare` uses `group`, ordered `levels` and `outcome`.
  Choose `welch_t`, `student_t` or `mann_whitney` for two independent groups.
  Choose `anova`, `welch_anova` or `kruskal` for multiple groups. Inspect every Holm contrast.
- `paired_compare` uses `paired_t` or `wilcoxon`. Pair on `subject` and report the second minus first.
  For long data use `condition`, two `levels` and `outcome`. Inspect marginal and paired means separately.
- `correlation` uses `x` and `y` with `pearson` or `spearman`. Define each Holm `family` in advance.
- `ols` takes a list of `predictors` and an `outcome`. Check HC3 intervals, residuals, Cook's D and RESET-2.
  If the squared fitted term adds no information, report RESET-2 as unavailable with its reason.
- `categorical` uses `group`, two `levels`, `outcome` and `event` with `fisher` or `chi_square`.
- Keep primary observations. Inspect the recorded IQR or influence refit before interpreting a change.

## 3. Build the release

Keep input, work and output directories disjoint. Reuse `/app/output` for a refined run.
The runner replaces regular delivery files atomically and rejects symlinks and parent traversal.
Omit `--plan` throughout if the case already contains the settings.

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/reconcile_runs.py" --plan analysis.json
```

## 4. Verify the estimates and evidence

```sh
python3 -B "$SKILL_ROOT/scripts/verify_release.py" --plan analysis.json
```

Check `report.md` against `analyses.json`, `members.json`, `exclusions.json` and `plot_data.json`.
Match the analysis ID and each visible SVG member to the primary estimate.
Read `numeric_check.json` and `result.json`. A missing optional renderer is a warning.
Keep the entire evidence bundle unless `allowed_files` explicitly restricts delivery.
See [contracts and examples](docs/contract_and_fallbacks.md) and [QA rules](docs/qa_rules.md).

| Finding | Response |
|---|---|
| Pending SQLite journal or WAL | Obtain a closed copy before reading. |
| Nonunique join keys | Confirm cardinality and identity. Never multiply mirror rows. |
| Missing visit | Keep the marginal value and exclude the incomplete subject from the test. |
| Sparse expected cell | Report the Fisher fallback and record the warning. |
| Changed statistic or plotted member | Withhold the estimate and rerun from the source. |

## 5. Finalize and check again

Inspect `contract_valid` and `output_contract_check.needs_agent_mapping` in `/app/output/result.json`.
Use the case and verified evidence to resolve outstanding keys. Save a JSON object with their top-level
values in `/app/work/contract_values.json`. For a pending mapping, run the commands below from `/app/work`
with `SKILL_ROOT` set to the absolute package directory.

```sh
python3 -B "$SKILL_ROOT/scripts/reconcile_runs.py" --finalize-values /app/work/contract_values.json
python3 -B "$SKILL_ROOT/scripts/verify_release.py" --plan analysis.json
```

Confirm `status` is `completed`, `contract_valid` is true and the mapping list is empty.
Check source paths and SHA-256 hashes, changes, uncertainty and every required artifact.
Correct unresolved inputs or mappings and repeat the build and checks before delivery.
