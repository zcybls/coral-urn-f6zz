---
name: strain-inference
description: Audit recorded measurements and verify group, paired, correlation, contingency and regression results against source tables.
---

# Analyze recorded measurements

Read `/input/case.json`, `task.md`, the dictionary and the actual tables. Confirm the sampling unit, group order,
subject identity and physical units. Never substitute remembered values from a named dataset.
Run from the skill directory. Set `--inbox`, `--bench` and `--release` for disjoint input, work and output roots.
Defaults are `/input`, `/app/work` and `/app/output`. Plan and value paths are relative to the work directory.

## Inspect, plan and verify

```sh
python -B scripts/test_contrasts.py --profile /input
python -B scripts/test_contrasts.py --plan study.json
python -B scripts/cross_check_stats.py --plan study.json
```

1. Check `ready`, `issues` and role candidates even if profiling exits 0. Read `input_digest.md` and `profile_full.json`.
2. Adapt `study.starter.json` to the question and save `study.json`. Omit `--plan` for a complete case.
   Case forms include `analyses`, `analysis_plan`, `plan.questions` and the confirmed single `design` route.
   Without a design the runner screens exploratory associations in a shared Holm family.
3. Read the CLI receipt, `result.json`, `report.md` and `recalculation.json`. Check each question and sensitivity.
   The verifier rebuilds source membership, estimates, intervals, Holm corrections, ledgers and plotted marks.

## Example study.json

Use the recorded headers. This example assumes one independent row per run and a documented titer unit.

```json
{
  "source": "attachments/measurements.csv",
  "record_key": "run",
  "title": "Recorded measurements by strain",
  "primary_analysis": "strains",
  "alpha": 0.05,
  "column_roles": {
    "run": "identifier", "strain": "categorical_coded", "detected": "categorical_coded",
    "hours": "numeric", "ph": "numeric", "titer": {"role": "numeric", "unit": "g/L"}
  },
  "cleaning": {"duplicate_policy": "retain"},
  "analyses": [
    {"id": "strains", "method": "welch_anova", "group": "strain", "outcome": "titer",
     "levels": ["1", "2", "3"], "question_text": "How do the three group means differ?"},
    {"id": "trend", "method": "spearman", "x": "hours", "y": "titer", "family": "associations",
     "where": [{"column": "hours", "op": ">=", "value": 12}]},
    {"id": "events", "method": "chi2", "group": "strain", "outcome": "detected", "event": "Y"},
    {"id": "model", "method": "ols", "predictors": ["hours", "ph"], "outcome": "titer"}
  ]
}
```

## Choose the design

| Question | Method and interpretation |
|---|---|
| Describe | `describe` takes an outcome and optional group. Inspect spread and missing values. |
| Two groups | `welch_t` (`t_test`), `student_t` or `mann_whitney` (`mann_whitney_u`). Contrast first minus second. |
| Multiple groups | `anova` (`oneway_anova`), `welch_anova` or `kruskal` (`kruskal_wallis`). Review all Holm contrasts. |
| Paired | `paired_t` or `wilcoxon`. Match `subject` with `before` and `after`, or `condition`, ordered levels and outcome. |
| Correlation | `pearson` or `spearman`. Complete pairs, Fisher z limits for n > 3 and Holm within each family. |
| Categories | `chi_square` (`chi2`) for r × c, `fisher` (`fisher_exact`) for 2 × 2. Inspect expected counts. |
| Regression | `ols` (`linear_regression`). Review HC3 and OLS intervals, residuals, Cook's D > 4/n and RESET-2. |

For `auto`, specify the design type and review `selection_reason` and the alternative on the same members.
Selection uses diagnostics before inferential p-values. A signed-rank test retains a mean-change t interval.
Statistical significance alone cannot establish practical importance, independence or causality.

## Plan controls and quality

- Use relative CSV, TSV or closed SQLite sources. Named `datasets` may override source, query, roles and cleaning.
- Keep codes categorical and IDs as text. Declare `"units":{"strength":"MPa"}`, question `unit` or role `unit_column`.
  Headers, measurement suffixes and companion columns can supply units. Unknown units stay `unit unspecified`.
  Mixed scales block the affected question. Confirm conversions against the dictionary before rerunning.
- Apply `where` before membership. Use `{"age":28,"group":["A","B"]}` or AND conditions with
  `==`, `!=`, `>`, `>=`, `<`, `<=`, `in` or `not_in`. Check `filter_excluded_count` separately from missing values.
- Set `primary_analysis`, `primary_question` or one `"primary":true` to bind receipt values and figure.
  Default to the first estimable question. Review each `unavailable` reason. A wholly unestimable plan fails.
- Supply `title`, `study_context`, `conclusions`, question `question_text` and `narrative` when supported by the task.
  Set a numeric `practical_threshold` on the estimate's scale. A question can override the study threshold.
- Compare `raw_snapshot.csv`, `cleaned.csv` and `row_quality.csv`. Check missing, invalid, duplicate and outlier flags.
  Keep outliers in the primary sample. Use `drop_exact` only with a documented cleaning justification.
- Inspect `descriptives.csv`, `posthoc.csv`, `assumptions.json`, `chart_rationale` and `plot_<id>.svg`.

## Deliver the contract

The compact receipt retains estimates. Full arrays and keys are in `analyses.json` and `analysis_evidence.json`.
Required report, data, evidence, replay and SVG/PNG/PDF filenames can bind automatically.
Use `"file_bindings":{"custom.md":"report.md"}` for explicit names. Respect `allowed_files` and retain work evidence.
On exit 2 inspect `missing_files` and `output_contract_check.needs_agent_mapping`. Supply only required nonempty
files in the release. Derive custom fields from saved facts and write `contract_values.json` in the work directory.
Run `python -B scripts/test_contrasts.py --finalize-values contract_values.json` and repeat the independent check.
Use `--finalize keys.json` for aliases. Verify `contract_valid` and `status` before reporting completion.
See [QA and method limits](docs/qa_rules.md) and [contract mapping](docs/contract_and_fallbacks.md).
