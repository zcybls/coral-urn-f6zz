---
name: strain-inference
description: Audit recorded scientific measurements, compare groups or paired readings, and check correlation, contingency and regression estimates against immutable source data.
---

# Interpret recorded study data

Read `/input/case.json`, `/input/task.md`, the data dictionary and the actual source tables first.
Never substitute remembered values from Concrete, Iris, Wine or another named dataset.
Confirm units, sampling design, subject identity and the intended comparison before interpreting a result.
Use the observed files even when their headers, precision or row counts differ from a published example.

## Four-step workflow

Run the commands from the skill directory. Use `--inbox`, `--bench` and `--release` to change the three disjoint roots.
The defaults are `/input`, `/app/work` and `/app/output`. Plans and value files are relative to the work directory.

1. Inspect the inputs. Profiling exits 0 even when a table needs review. Read `ready`, `issues`,
   `/app/work/input_digest.md` and `/app/work/study.starter.json`. Adapt the draft to the recorded question.

```sh
python3 -B scripts/test_contrasts.py --profile /input
```

2. Save the plan as `/app/work/study.json` and run it. A case may already contain `analyses`, `analysis_plan`,
   `plan.questions` or a single `design`. Omit `--plan` for a complete case or for an exploratory screen.
   Review the screen, refine the question, then rerun in the same release folder. Keep foreign files elsewhere.

```sh
python3 -B scripts/test_contrasts.py --plan study.json
```

3. Independently check source SHA-256, included members, statistics, intervals, effects, Holm families and artifacts.
   Use the same plan for verification. Inspect `report.md` alongside the estimates and `recalculation.json`.

```sh
python3 -B scripts/cross_check_stats.py --plan study.json
```

4. Inspect `output_contract_check.needs_agent_mapping` in `result.json`. For remaining custom fields, read
   `analysis_evidence.json` and derive `/app/work/contract_values.json` programmatically from its `facts` object.
   Map each requested name to a concrete number, string, list, object or boolean. Preserve the case identifier.
   Finalize the saved run without refitting, then confirm `contract_valid`, `status` and the artifact inventory.

```sh
python3 -B scripts/test_contrasts.py --finalize-values contract_values.json
```

## Multi-question study.json

Use the recorded headers in place of these example names. Each row here represents one independent run.
The two strain questions compare the same three recorded codes. The model holds the other predictor fixed.

```json
{
  "source": "attachments/measurements.csv",
  "record_key": "run",
  "alpha": 0.05,
  "column_roles": {
    "run": "identifier", "strain": "categorical_coded", "detected": "categorical_coded",
    "hours": "numeric", "ph": "numeric", "titer": "numeric"
  },
  "cleaning": {"duplicate_policy": "retain"},
  "analyses": [
    {"id": "strains", "type": "group_comparison", "method": "welch_anova",
     "group": "strain", "outcome": "titer", "levels": ["1", "2", "3"]},
    {"id": "trend", "type": "correlation", "method": "spearman",
     "x": "hours", "y": "titer", "family": "associations"},
    {"id": "events", "type": "categorical", "method": "chi_square",
     "group": "strain", "outcome": "detected", "event": "Y"},
    {"id": "model", "type": "ols", "method": "ols",
     "predictors": ["hours", "ph"], "outcome": "titer"}
  ]
}
```

## Method reference

Choose among 13 inferential methods, a descriptive summary and diagnostic selection with `auto`.
Assign each question a unique `id` or `analysis_id`. An analysis can specify its own `alpha` and named `dataset`.

| Question type | Methods | Evidence to review |
|---|---|---|
| `describe` | `describe` | Use `outcome` and optional `group`. Review the distribution and missing counts. |
| `group_comparison`, two groups | `auto`, `welch_t`, `student_t`, `mann_whitney` | First minus second, mean difference and Hedges' g, or Hodges-Lehmann shift and rank-biserial r. |
| `group_comparison`, two or more groups | `auto`, `anova`, `welch_anova`, `kruskal` | For three or more groups review eta or epsilon squared and every Holm-adjusted contrast. |
| `paired_comparison` | `auto`, `paired_t`, `wilcoxon` | Match `subject`, then compare `after` minus `before`. Check Cohen's dz or matched rank-biserial r. |
| `correlation` | `auto`, `pearson`, `spearman` | Use complete `x`, `y` pairs. Fisher z limits need n > 3 and are approximate for ranks. Holm applies within each `family`. |
| `categorical` | `auto`, `chi_square`, `fisher` | Pearson chi-square supports r × c with expected counts and Cramér's V. Fisher requires 2 × 2 and provides conditional odds limits and Newcombe risk differences. |
| `ols` | `ols` | Select one or more `predictors`. Compare OLS and HC3 intervals, R², adjusted R², residuals, Breusch-Pagan, Cook's D > 4/n and RESET-2. |

For long pairs use `subject`, `condition`, two ordered `levels` and `outcome`. Review unmatched subjects separately.
For automatic selection read `primary.selection_reason` and the alternative `sensitivity` on the same members.
Design, Shapiro-Wilk, Brown-Forsythe and expected counts guide selection. Never select by the smaller test p-value.
Treat sparse larger tables cautiously. Automatic selection uses a likelihood-ratio sensitivity for larger tables.
Rank results address stochastic ordering. The shift interval uses approximate rank-sum inversion.
The paired t interval describes mean change even when the test uses signed ranks.

## Sources, roles and quality

- Supply a relative CSV, TSV or frozen SQLite `source`. For several sources use a named `datasets` object.
  A dataset can override `source`, `table`, `sql`, `column_roles` and `cleaning` for its questions.
- Select an ordinary SQLite table or one read-only SELECT, WITH or schema PRAGMA. Allowed schema reads are
  `table_info`, `table_list`, `index_list`, `foreign_key_list` and `database_list`. Immutable query-only access
  blocks writes, DDL, ATTACH and unapproved functions. Use a closed database without pending journal changes.
- Treat class codes such as 1, 2 and 3 as `categorical_coded`. Reserve `numeric` for recorded measurements.
  Keep `identifier` values as labels. For a single confirmed `design`, document the roles and group order.
- Compare `raw_snapshot.csv` with `cleaned.csv`. Missing and invalid numeric cells stay blank, never zero-filled.
  The four separate ledgers in `row_quality.csv` are `missing_cols`, `invalid_numeric_cols`, `exact_duplicate_group`
  and `outlier_flags`. Tukey 1.5 × IQR and modified-Z magnitude above 3.5 flag observations for review.
- Retain duplicates by default. Use `"cleaning": {"duplicate_policy": "drop_exact", "justification": "Confirmed export copy"}`
  only with evidence for the stated reason. Review duplicate and outlier sensitivity alongside primary estimates.
- Read `descriptives.csv`, `posthoc.csv`, `assumptions.json` and diagnostic figures. Inspect `figure_hashes` and warnings.
  Exploratory group screens and correlations share a Holm family. Describe these findings as exploratory.

## Delivery and interpretation

Open contracts keep the full evidence. A nonempty `allowed_files` list diverts unlisted files to `/app/work/evidence/`.
Keep the canonical evidence unchanged. Review unresolved fields even when the numerical checks pass.
Use `--finalize keys.json` for aliases and `--finalize-values` for literal values. Both may accompany `--plan`.
A 95% mean interval does not describe the range of individual observations. Non-significance cannot show equivalence.
Check practical importance against a meaningful difference. Independence and causation require design evidence.
Mixed or longitudinal models, survival analysis, equivalence or TOST, multiple imputation, mediation and causal
identification are outside the built-in methods. Document the required analysis and preserve applicable summaries.
See [QA rules](docs/qa_rules.md) and [contract mapping](docs/contract_and_fallbacks.md) for verification details.
