---
name: strain-inference
description: Profile scientific tables, confirm study variables and evaluate group, paired, correlation, binary or regression evidence with uncertainty and independent raw-data checks.
---

# Interpret recorded study data

Read `/input/case.json`, `/input/task.md` and the data dictionary.
Identify the observational unit and distinguish codes, ordered visits and continuous measurements.
Record the question, direction and error rate before examining inferential results.

## Select a route

- Without a design or analyses, the runner profiles all supported tables as exploratory.
  Check the distinct values and missing counts before using an integer as a predictor.
  Do not pool profile row counts across copies of the same records.
- For `groups`, `binary` or `regression` use `design` and confirm roles in `semantics`.
  Each selected field needs a `meaning`, a `role` and `confirmed` set to true.
  Justify low-cardinality integer predictors with `numeric_basis`. Keep integer class codes categorical.
- For paired observations and correlations use `analyses` with a unique `analysis_id` per question.
  A single `design` with mode `paired` or `correlation` also works.
- Use `source` with a CSV, TSV or frozen SQLite file. Select an ordinary `table` or supply `sql`.
  Restrict SQL to one read-only SELECT or WITH statement.
- Keep `derive` explicit. Use named columns for ratios, differences, logarithms and bin cut points.

## Minimal plan

Save this supplemental object as `/app/work/study.json`. The original case supplies its own ID and contract.
The example treats the two recorded readings as a pair within each batch.

```json
{
  "source": "attachments/observations.csv",
  "record_key": "run",
  "derive": {"change": "after - before"},
  "analyses": [
    {
      "analysis_id": "paired_change",
      "method": "paired_t",
      "subject": "run",
      "before": "before",
      "after": "after"
    },
    {
      "analysis_id": "association",
      "method": "spearman",
      "x": "before",
      "y": "after",
      "family": "visit_associations"
    }
  ]
}
```

## Run the study

Use separate input, work and output directories. Start with an empty output directory.
Read `/app/work/input_digest.md` for source counts, code candidates and contract requirements.
Copy `/app/work/study.starter.json` to `study.json` and edit the draft to match the question.
Profiling exits 0 even with open questions. Use `ready` and `issues` to guide confirmation.
Omit `--plan` for a self-contained case or an exploratory screen.
For a supplemental binding file pass `--finalize keys.json` to the runner and checker.

```sh
SKILL_ROOT=/skills/weekly-skill
[ -d "$SKILL_ROOT/scripts" ] || SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/test_contrasts.py" --profile /input
python3 -B "$SKILL_ROOT/scripts/test_contrasts.py" --plan study.json
python3 -B "$SKILL_ROOT/scripts/cross_check_stats.py" --plan study.json
```

## Interpret the evidence

- For two independent groups retain Welch and Mann–Whitney. For larger sets review ANOVA and Kruskal–Wallis.
  Inspect normality, variance and Holm contrasts. A high p-value cannot establish equivalence.
- For binary outcomes verify event coding, group order, conditional odds limits and risk difference.
- For regression check HC3 intervals, residual behavior, leverage, Cook's D and RESET-2.
- For `paired_t` and `wilcoxon` verify subject identity and second-minus-first direction.
  Long data need `subject`, `condition`, ordered `levels` and `outcome`. Review incomplete pairs separately.
- For `pearson` and `spearman` review complete-case counts, Fisher z intervals and Holm family adjustment.
- Keep all legitimate replicates in the primary sample. Review the exact-copy sensitivity separately.
- Read `report.md` with `result.json` and `recalculation.json`. Rerun `reproduce.py` on the original inputs.
  Check [QA rules](docs/qa_rules.md) and [contract mapping](docs/contract_and_fallbacks.md).

## Failure and fallback

| Finding | Response |
|---|---|
| No declared plan | Label the table inventory exploratory and avoid confirmatory conclusions. |
| Unconfirmed role or repeated record key | Inspect the audit ledgers and resolve identity before fitting. |
| Singular regression | Retain the descriptive evidence and identify the failed assumption. |
| Optional plotting backend absent | Keep verified estimates and disclose the missing diagnostic. |
| Changed data or inconsistent interval | Withhold interpretation and recompute from the original source. |

## Budget

Use up to 64 requests and 900 seconds. Allocate 12 requests and 150 seconds to source review,
14 and 180 to role confirmation, 22 and 330 to estimation and diagnostics,
and 16 and 240 to independent checks and final delivery.
