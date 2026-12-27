---
name: strain-inference
description: Audit recorded measurements and verify group, paired, correlation, contingency and regression results against source tables.
---

# Analyze recorded measurements

Read `/input/case.json`, `task.md`, the data dictionary and the actual tables. Confirm the sampling unit,
independence, subject IDs, group order and physical units. Always recompute from the current input files.
Never reuse remembered values, even if only the headers, precision or row count differ from a familiar example.

Run from the skill directory. Keep `--inbox`, `--bench` and `--release` disjoint. Their defaults are
`/input`, `/app/work` and `/app/output`. Plan and value paths are relative to the work directory.

## Step 1. Profile the input

```sh
python3 -B scripts/test_contrasts.py --profile /input
```

Even on exit 0, check `ready` and `issues`. Compare `input_digest.md`, `profile_full.json` and
`study.starter.json` with the dictionary. Confirm the source, column roles and questions before saving `study.json`.

## Step 2. Run the study

```sh
python3 -B scripts/test_contrasts.py --plan study.json
```

Omit `--plan` here and in Step 3 for a complete case or an exploratory screen. Cases can supply
`analyses`, `analysis_plan`, `plan.questions` or a confirmed single `design`. Without a design, treat
all screened associations as exploratory and review the shared Holm correction across tables.

## Step 3. Verify independently

```sh
python3 -B scripts/cross_check_stats.py --plan study.json
```

The checker rereads the sources and verifies membership, estimates, intervals, Holm adjustments,
audit ledgers and plotted marks. Compare the CLI receipt and `result.json` with `report.md` and
`recalculation.json` where available. Inspect each sensitivity analysis and resolve any discrepancy.

## Step 4. Complete any outstanding contract requirements

For a partial receipt, inspect `output_contract_check.needs_agent_mapping` and `missing_files` first.
Derive requested values from `facts` in `analysis_evidence.json` and save them in `contract_values.json`.
Supply missing nonempty files at their required release paths. Use `{}` if only files were missing.

```sh
python3 -B scripts/test_contrasts.py --finalize-values contract_values.json
```

Use `--finalize keys.json` for aliases. Then repeat Step 3 and confirm `contract_valid` is true and
`status` is `completed`. On exit 2, resolve any input or contract errors before claiming completion.

## Example study.json for independent runs with titer in g/L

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

For `"method":"auto"`, set `type` as shown below. For description and regression, specify the method directly.

| Question | `type` for `auto` | Methods and checks |
|---|---|---|
| Two groups | `group_comparison` | `welch_t` (`t_test`), `student_t` (manual) or `mann_whitney` (`mann_whitney_u`). First minus second. |
| Multiple groups | `group_comparison` | `anova` (`oneway_anova`), `welch_anova` or `kruskal` (`kruskal_wallis`). Review all Holm contrasts. |
| Paired | `paired_comparison` | `paired_t` or `wilcoxon`. Match `subject` with `before` and `after`, or `condition`, ordered levels and outcome. |
| Correlation | `correlation` | `pearson` or `spearman`. Use complete pairs, Fisher z limits for n > 3 and Holm within each family. |
| Categories | `categorical` | `chi_square` (`chi2`) for r × c, `fisher` (`fisher_exact`) for 2 × 2. Check expected counts. |
| Describe | — | `describe` takes an outcome and optional group. Check spread and missingness. |
| Regression | — | `ols` (`linear_regression`). Compare OLS and HC3 intervals, residuals, Cook's D > 4/n and RESET-2. |

Automatic selection uses the design and diagnostics such as Shapiro–Wilk, Brown–Forsythe and expected counts.
Never select a method by its inferential p-value. Review `selection_reason` and the alternative on the same members.

## Plan controls and data audit

- Use relative CSV, TSV or closed SQLite sources. Named `datasets` may override source, query, roles and cleaning.
- Assign integer group codes such as `1, 2, 3` to `categorical_coded`. Preserve IDs as `identifier` text with leading zeros.
  Compare `raw_snapshot.csv` with `cleaned.csv`. Leave missing and invalid numeric cells blank. Never fill them with zero.
- Audit the four flags independently in `row_quality.csv`. Check `missing_cols`, `invalid_numeric_cols`,
  `exact_duplicate_group` and `outlier_flags`. Tukey fences at 1.5 × IQR and absolute Modified-Z > 3.5
  only flag observations. Retain them in the primary sample. Use `drop_exact` only with a documented `duplicate_justification`.
- Use `"units":{"strength":"MPa"}` or set `unit` or `unit_column` on the question or column role.
  Check header units, measurement suffixes and companion fields. Unknown units stay `unit unspecified`.
  Mixed units block the affected question. Harmonize them using the dictionary before rerunning.
- Apply `where` before membership. Use `{"age":28,"group":["A","B"]}` or AND conditions with
  `==`, `!=`, `>`, `>=`, `<`, `<=`, `in` or `not_in`. Check `filter_excluded_count` separately from missing values.
- Set `primary_analysis`, `primary_question` or one `"primary":true` for receipt values and the main figure.
  By default, the first estimable question is primary. Review each `unavailable` reason and sample size.
  Other estimable questions can proceed. A plan with none estimable fails.
- Supply `title`, `study_context`, `conclusions`, question `question_text` and `narrative` when supported by the task.
  Set a numeric `practical_threshold` on the estimate's scale. A question can override the study threshold.

## Interpret and deliver

Inspect `descriptives.csv`, `posthoc.csv` and `assumptions.json`. Use `chart_rationale` to read each diagnostic
plot in `plot_<id>.svg`. Check residual patterns and influential observations in the regression panels.
A 95% confidence interval for a mean does not describe the range of individual observations.
Rank comparisons assess stochastic ordering. Interpreting a median shift requires additional shape assumptions.
For paired tests, report second minus first. The signed-rank result includes a t interval for mean change.
Non-significance (`p > alpha`) cannot prove equivalence. Statistical significance alone cannot establish
practical importance, independence or causality.

Mixed-effects or longitudinal models, survival analysis, equivalence testing (TOST), multiple imputation, mediation
and causal identification are outside the built-in methods. Document the limitation, retain appropriate
descriptive statistics and never substitute an unsuitable built-in test.

The compact receipt retains estimates. Full evidence is in `analyses.json`, `inference.json` or `analysis_evidence.json`
as applicable. Required report, data, evidence, replay and SVG/PNG/PDF filenames can bind automatically.
Use `"file_bindings":{"custom.md":"report.md"}` for explicit names. Respect `allowed_files` and retain work evidence.
See [QA and method limits](docs/qa_rules.md) and [contract mapping](docs/contract_and_fallbacks.md).
