# Contract and fallback behavior

## Files and result fields

Keep the case identifier and contract in the input. A supplemental plan cannot replace either.
Use `required`, `required_fields` or `properties` for top-level result keys.
Use `required_files` or `expected_files` for mandatory artifacts. A required path is checked for content.
A list of required files alone leaves the evidence directory open, as does an empty `allowed_files` list.
The checker compares the complete file inventory and required result fields. A nonempty `allowed_files` list
must include `result.json` and all required paths. Other evidence goes to `<bench>/evidence/`.
Use a separate work directory per case and retain it for the verifier.
The verifier combines the two locations in a temporary directory for a restricted release.
A closed object with `additionalProperties: false` restricts JSON fields independently of the file list.

```json
{
  "case_id": "F07",
  "output_contract": {
    "required": ["observations", "report"],
    "required_files": ["report.md", "result.json"],
    "allowed_files": ["report.md", "result.json"]
  },
  "result_keys": {"observations": "n"}
}
```

## Which question supplies the receipt?

In a multi-analysis plan, `n` counts eligible rows across analyzed views. `sample_size` counts members of
the question selected by `primary_analysis`, `primary_question` or a single question's `"primary": true`.
Conflicting or unknown IDs fail validation. Without a selection, the first estimable question supplies
`method`, `sample_size`, `figure`, and applicable `p_value`, `confidence_interval` and `effect_size`.
An explicitly selected unavailable question retains its own counts and limitation. No p-value is borrowed.
For a simple linear model the receipt uses the HC3 slope test and interval. With several predictors the
overall p-value tests the classical model F statistic. Each term has separate OLS and HC3 limits.

Read full estimates, keys and vectors from `analyses.json` or `analysis_evidence.json` under `facts.analyses`.
The receipt exposes `analyses` and `findings`. Request `statistics`, `summary` or `results` through the contract
or a `result_keys` binding when needed. Regression vectors and covariance matrices stay in full evidence.
The receipt replaces long membership lists (over 50) and model vectors with `included_count`,
`max_cooks_d`, `flagged_cooks_count` and `full_evidence_file` as applicable. Short non-model results stay intact.
The verifier regenerates that projection and checks scalar values, estimates, intervals and artifact hashes.

For a confirmed regression with more than 50 observations, `findings` retains the model statistics and
influence counts. Read full vectors from `inference.json` and any exact-copy refit from
`duplicate_sensitivity.json`. The checked coefficient table in `recalculation.json` supplies both OLS
and HC3 uncertainty. Smaller confirmed regressions keep their original receipt fields and vectors.

Exploratory receipts list the source profiles once under `tables`. Request `profile`, `summary` or `findings`
explicitly for another copy. Above ten tests, `exploratory_screen.tests` retains one summary per test,
including raw and Holm-adjusted probabilities. See `facts.exploratory_screen` in `analysis_evidence.json`
for the complete tests, diagnostics, group summaries and pairwise contrasts.

## Required file names

Use release-relative paths. Explicit bindings such as `"file_bindings":{"custom.md":"report.md"}` select
a generated source. They cannot replace a standard file or bypass the allowlist. Automatic bindings use
the filename stem and extension. Existing standard artifacts take precedence.

| Requested file | Recognized words and source |
|---|---|
| Markdown | caption or legend gives a primary figure caption. Report, summary, analysis, interpretation, finding or result gives the report. |
| JSON | evidence, audit or quality gives full canonical evidence. Assumption or diagnostic gives assumptions. Estimate, result, summary, stat or finding gives analysis results. |
| CSV | clean or processed gives cleaned records. Raw or snapshot gives source records. Quality, issue, flag or audit gives the row ledger. Desc or profile gives descriptives. Posthoc or pairwise gives contrasts. |
| Python | reproduce, replay, analysis, run or script gives the standalone replay. |
| SVG, PNG, PDF | The primary figure is used. PNG and PDF use 180 DPI Matplotlib rendering for study charts or a PyMuPDF fallback. |

An unknown required file such as `custom_memo.txt` leaves the computed artifacts available with a partial
receipt. Review `missing_files`, put the required nonempty regular file at its exact release path and supply
`{}` in the work value file when no fields need mapping. Run standalone finalization, then the checker.
The publisher verifies the prior draft, records the supplied file's SHA-256 in canonical evidence and
refreshes evidence copies. Subsequent edits or undeclared files fail verification. Keep the originals for replay.

A verified draft can be rerun in place for the same case. The publisher checks file ownership,
stages and verifies the replacement, backs up prior files, then replaces files atomically and rolls
back publication errors. Keep the work evidence directory and release exclusive to this case.
An unexpected file, an unsafe path or a link prevents replacement.

### Complete custom fields

Read `output_contract_check.needs_agent_mapping`. Under an open contract the receipt keeps every
requested field, even while `contract_valid` is false. An unavailable required value stays unresolved.
A schema with `additionalProperties` set to false must explicitly allow the check fields to display them.
For a contract requesting the first estimate and a list of used variables, write the values from evidence.

```python
import json
from pathlib import Path

release = Path("/app/output")
work = Path("/app/work")
evidence = release / "analysis_evidence.json"
if not evidence.is_file():
    evidence = work / "evidence" / evidence.name
saved = json.loads(evidence.read_text(encoding="utf-8"))
facts = saved["facts"]
values = {"case_id": saved["case_id"], "primary_probability": facts["p_value"],
          "measured_columns": facts["variables"]}
(work / "contract_values.json").write_text(json.dumps(values, allow_nan=False), encoding="utf-8")
```

Use the actual requested keys. Run `test_contrasts.py --finalize-values contract_values.json` to validate
the original hashes and update the receipt. A values-only pass leaves canonical evidence unchanged. Literal strings, including a name
such as `n`, keep their exact value. A mismatched case or incomplete claim of completion fails validation.
Use `--finalize keys.json` for fact aliases or a mixture of fact names and concrete values. Its wrapped form
`{"result_keys":{"primary_probability":"p_value"}}` selects a named fact. Computed facts are immutable.
A combined run with `--plan` recalculates the study before applying the values. Replay reproduces the analysis.
Keep any case-specific value file for finalizing a new replay.

The exploratory route supports `tables`, `profile`, `summary`, `table_count`, `row_count` and `exploratory`.
The confirmed-design route provides `statistics`, `findings`, `p_value` and design-specific fields
such as `coefficients`, `r_squared`, `risk_difference`, `effect_size` or `comparisons`.

## Sources and derivation

SQLite reads a closed, immutable snapshot. An active journal or WAL blocks reading.
Use `table` for an ordinary table or `sql` for one SELECT, WITH or permitted schema PRAGMA.
The five schema reads are `table_info`, `table_list`, `index_list`, `foreign_key_list` and `database_list`.
Alias repeated field names. The connection rejects writes, extensions and unapproved functions.
UTF-8, UTF-16 and GB18030 delimited tables use headings in the first record.
A TSV uses tabs. Preserve text identifiers, including their leading zeros.

```json
{
  "derive": {
    "ratio": "post / pre",
    "log_ratio": "log(ratio)",
    "band": {"column": "hours", "bins": [12, 24], "labels": ["early", "middle", "late"]}
  }
}
```

Computed columns follow declaration order. Use `col("initial reading")` for a heading containing spaces.
Cut points start a new interval, so a value of 12 is in the middle band.
Arithmetic domain errors and missing operands yield missing values. Inspect affected members.
No attributes, subscripts, arbitrary functions or assignments are evaluated.

## Confirmed designs

```json
{
  "source": "assay.sqlite",
  "sql": "SELECT strain, titer FROM observations ORDER BY run",
  "design": {"mode": "groups", "outcome": "titer", "group": "strain",
             "levels": ["1", "2"], "independent": true, "alpha": 0.05},
  "semantics": {
    "strain": {"role": "category", "meaning": "Recorded strain code", "confirmed": true},
    "titer": {"role": "quantitative", "meaning": "Recorded titer in g/L", "confirmed": true}
  }
}
```

For `binary` use the outcome role `binary` and specify an exact `event` label.
For `regression` supply `predictors` in order and confirm each quantitative interpretation.
Without a plan the runner profiles data and screens associations with a shared exploratory Holm correction.
Confirm the design and variable meanings before interpreting an effect.
Duplicate sensitivity omits subsequent exact copies and reruns the same method.
When the reduced model cannot be estimated, its reason stays alongside the primary findings.

## Incomplete data

Use `subject` plus `before` and `after` for wide pairs. In long data, supply `condition`, `levels`
and `outcome`. Repeated subject-condition combinations need resolution before a paired test.
Missing mandatory files, changed source evidence, wholly unestimable studies and unbound required fields
lead to exit 2. In a multi-question plan an unestimable question is marked `unavailable`. Review its reason,
sample sizes and warnings alongside the remaining questions. Missing columns, malformed plans, role errors
and unsafe paths invalidate the plan. An absent optional renderer or an unavailable sensitivity refit is recorded as a warning.
