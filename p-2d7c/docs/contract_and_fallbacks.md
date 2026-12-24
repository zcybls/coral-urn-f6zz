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

In a multi-analysis plan, `n` counts eligible observation rows and `sample_size` counts members of
the first primary analysis. They differ for long-format pairs or incomplete cases.
`analyses`, `statistics` and `findings` contain the full set of estimates keyed by analysis ID.
`p_value`, `method`, `included_keys` and an available `confidence_interval` describe the first analysis.
Use the per-analysis values for reports about later questions.
The `--finalize` flag, also named `--contract-overlay`, accepts a work-relative binding file such as
`{"result_keys":{"primary_probability":"p_value"}}` on both commands. The runner recomputes the release
from input into an empty destination. A binding cannot replace the status, case ID or an existing fact.
The exploratory route supports `tables`, `profile`, `summary`, `table_count`, `row_count` and `exploratory`.
The confirmed-design route provides `statistics`, `findings`, `p_value` and design-specific fields
such as `coefficients`, `r_squared`, `risk_difference`, `effect_size` or `comparisons`.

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
The screening mode only profiles data. Supply a design once variable meanings are known.
Duplicate sensitivity omits subsequent exact copies and reruns the same method.
When the reduced model cannot be estimated, its reason stays alongside the primary findings.

## Incomplete data

Use `subject` plus `before` and `after` for wide pairs. In long data, supply `condition`, `levels`
and `outcome`. Repeated subject-condition combinations need resolution before a paired test.
Mandatory missing files, changed source evidence, unusable estimates and unbound required fields
lead to exit 2. An absent optional renderer or an unavailable sensitivity refit is recorded as a warning.
