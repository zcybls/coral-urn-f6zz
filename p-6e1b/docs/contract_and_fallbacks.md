# Contract and fallback behavior

## Files and result fields

Keep the case identifier and contract in the input. A supplemental plan cannot replace either.
Use JSON Schema `required` with `properties`, nested field objects with `type`, `required` and `value`,
or `required_fields` for top-level result keys.
Use `required_files` or `expected_files` for mandatory artifacts. A required path is checked for content.
A missing or empty `allowed_files` leaves the evidence directory open. A nonempty list
must include `result.json` and all required paths. Other evidence goes to `<bench>/evidence/`.
Use a separate work directory per case and retain it for the verifier.
The verifier combines the two locations in a temporary directory for a restricted release.
A closed object with `additionalProperties: false` restricts analysis fields independently of the file list.
The result retains case identity, status, source hashes, uncertainty, change record, artifacts and contract checks.
Review `output_contract_check.needs_agent_mapping` and supply evidence-backed values using
`--finalize-values contract_values.json`. Confirm the resulting `contract_valid` flag and rerun verification.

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

In a multi-analysis plan, `n` counts eligible observation rows and `sample_size` counts members of
the first primary analysis. They differ for long-format pairs or incomplete cases.
`analyses`, `statistics` and `findings` contain the full set of estimates keyed by analysis ID.
`p_value`, `method`, `included_keys` and an available `confidence_interval` describe the first analysis.
Use the per-analysis values for reports about later questions.
For the original decimal summaries, bind a closed contract to `statistics`.
A missing required plate blocks completion. An optional plate can be absent with a warning.

## Sources and derivation

SQLite reads a closed, immutable snapshot. An active journal or WAL blocks reading.
Give `table` for a stored ordinary table or `sql` for a single SELECT or WITH query.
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

## Named queries and joins

```json
{
  "csv": "titers.csv",
  "database": "review.db",
  "base": "csv",
  "record_key": "run",
  "sql_queries": {
    "copy": "SELECT run, titer FROM readings",
    "meta": "WITH m AS (SELECT run, strain FROM codes) SELECT * FROM m"
  },
  "reconcile": {"right": "copy", "on": "run", "metrics": ["titer"]},
  "joins": [{"right": "meta", "on": "run", "validate": "many_to_one"}],
  "analyses": [{"analysis_id": "by_strain", "method": "describe", "outcome": "titer", "group": "strain"}]
}
```

Queries can also be a list of `name`, `database` and `sql` records.
A mirror is checked by exact ID. The primary record contributes once when selected fields agree.
Declare `exact` for categorical comparison fields where numeric equivalence is inappropriate.
Join `on` accepts a single column or a list. Use `validate` or `cardinality` with `one_to_one` (`1:1`),
`many_to_one` (`m:1`) or `one_to_many` (`1:m`). The declared unique side is checked across all keys.
Missing keys, absent or conflicting declarations and many-to-many joins stop the analysis.
The default is `inner`. A `left` join retains unmatched left rows with missing right-hand values.
For one-to-many results declare a unique composite `member_key`, for example `["run","visit"]`.
Aliasing conflicting non-key headings is mandatory. A query result is never automatically appended.

## Measurement roles and report templates

Declare `column_roles` at the plan or analysis level, for example `{"id":"identifier","visit":"categorical","hours":"continuous"}`.
An undeclared quantitative column with two through six distinct integer levels remains in the calculation
with an advisory. Review its meaning before drawing conclusions. Explicit categorical and identifier
roles prevent use as a measurement. A binary predictor may yield a valid HC3 fit with an unidentifiable
RESET-2 term. In that case the diagnostic carries a reason and no p-value.

Use inline `report_template` or an input-relative `report_template_file`. In a multistep plan,
`{{n}}` counts reconciled rows and `{{sample_size}}` counts the first analysis's primary members.
`{{by_strain.primary.mean}}` refers to the named analysis. For the decimal summary route,
`{{groups.F07.primary.mean}}` uses the independently verified rounded group mean.
Use `metric_bindings` to map a shorter name to a measured field. Unknown or nonscalar values
and malformed placeholders fail verification. The template is never evaluated as code.

## Incomplete data

Use `subject` plus `before` and `after` for wide pairs. In long data, supply `condition`, `levels`
and `outcome`. Repeated subject-condition combinations need resolution before a paired test.
Mandatory missing files, changed source evidence, unusable estimates and unbound required fields
lead to exit 2. An absent optional renderer or an unavailable sensitivity refit is recorded as a warning.


Reruns replace verified files atomically. Open runs preserve unrelated files. If a stricter file list
excludes existing unrelated files, recover them under the work directory at the path recorded in
`output_contract_check.previous_output_directory`.
